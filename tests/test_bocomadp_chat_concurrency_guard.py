"""入口并发闸机测试：目标识别、会话绑定、占位释放、节流响应、编排上下文。"""

from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

from bocomadp.adapters.bocomagent.concurrency import session_targets
from bocomadp.adapters.bocomagent.concurrency.chat_concurrency_guard import (
    ChatConcurrencyGuard,
    ChatConcurrencyGuardMiddleware,
    ConcurrencySlot,
    extract_target,
)
from bocomadp.adapters.bocomagent.concurrency.concurrency_target import (
    current_orchestration_target,
    workspace_owner_key,
)


class _FakeGuard(ChatConcurrencyGuard):
    def __init__(self, *, allow: bool = True, run_active: list[bool] | None = None):
        super().__init__()
        self.allow = allow
        self.acquired: list[tuple[str, str]] = []
        self.released: list[tuple[str, str]] = []
        self.refreshed: list[tuple[str, str]] = []
        self.run_active_seq = list(run_active or [False])
        self.release_event = asyncio.Event()

    async def acquire(self, slot: ConcurrencySlot):
        self.acquired.append((slot.key, slot.member))
        return None if self.allow else "user"

    async def refresh(self, slot: ConcurrencySlot):
        self.refreshed.append((slot.key, slot.member))

    async def release(self, slot: ConcurrencySlot):
        self.released.append((slot.key, slot.member))
        self.release_event.set()

    async def run_active(self, session_id):
        if self.run_active_seq:
            return self.run_active_seq.pop(0)
        return False


def _make_app(
    guard: _FakeGuard,
    *,
    captured: list[dict] | None = None,
    status: int = 200,
    multi_chunk: bool = False,
):
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse, StreamingResponse

    app = FastAPI()
    captured = captured if captured is not None else []

    @app.post("/api/sessions")
    async def create_session(payload: dict):
        captured.append({"kind": "create", "payload": payload})
        return JSONResponse(
            status_code=201,
            content={"id": "sess-new", "title": payload.get("title", "")},
        )

    @app.post("/api/sessions/{session_id}/action")
    async def session_action(session_id: str, payload: dict):
        captured.append(
            {
                "kind": "action",
                "session_id": session_id,
                "action": payload.get("action"),
            }
        )
        return JSONResponse(
            content={"message": "Session deleted successfully"}
        )

    @app.post("/api/sessions/{session_id}/messages")
    async def send_message(session_id: str, payload: dict):
        captured.append(
            {
                "kind": "chat",
                "session_id": session_id,
                "payload": payload,
                "owner": workspace_owner_key("sub-agent", "main-agent"),
                "orchestration": current_orchestration_target(),
            }
        )
        if status == 202:
            return JSONResponse(status_code=202, content={"runId": "run-1"})
        if status >= 400:
            return JSONResponse(status_code=status, content={"detail": "err"})

        async def stream():
            if multi_chunk:
                yield "data: first\n\n"
                await asyncio.sleep(0.05)
                yield "data: second\n\n"
            else:
                yield "data: ok\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream")

    app.add_middleware(
        ChatConcurrencyGuardMiddleware,
        guard=guard,
        release_poll_interval=0.01,
        max_hold_seconds=1.0,
    )
    return app


def _request(
    app,
    method: str,
    path: str,
    *,
    body: dict | None = None,
    headers: dict | None = None,
    bound=None,
    bind_mock: AsyncMock | None = None,
    clear_mock: AsyncMock | None = None,
    resolve_mock: AsyncMock | None = None,
):
    import httpx

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            return await client.request(
                method, path, json=body, headers=headers or {}
            )

    resolve = resolve_mock or AsyncMock(return_value=bound)
    bind = bind_mock or AsyncMock()
    clear = clear_mock or AsyncMock()
    with patch.object(
        session_targets, "resolve_session_target", new=resolve
    ), patch.object(
        session_targets, "bind_session_target", new=bind
    ), patch.object(
        session_targets, "clear_session_target", new=clear
    ):
        response = asyncio.run(run())
    response._mocks = {  # type: ignore[attr-defined]
        "resolve": resolve,
        "bind": bind,
        "clear": clear,
    }
    return response


class TargetExtractionTests(unittest.TestCase):
    def test_agent_target_from_body(self) -> None:
        scope = {"headers": []}
        self.assertEqual(
            extract_target({"agent": "agent-1"}, scope), ("agent", "agent-1")
        )

    def test_orchestration_target_requires_header(self) -> None:
        body = {"orchestration": {"patternType": "DEBATE"}}
        self.assertIsNone(extract_target(body, {"headers": []}))
        scope = {
            "headers": [(b"x-adp-orchestration-id", b"INTENT.DEAL")]
        }
        self.assertEqual(
            extract_target(body, scope), ("orchestration", "INTENT.DEAL")
        )

    def test_no_target(self) -> None:
        self.assertIsNone(extract_target({"content": "hi"}, {"headers": []}))


class GuardMiddlewareTests(unittest.TestCase):
    def test_agent_request_acquires_and_releases(self) -> None:
        guard = _FakeGuard()
        captured: list[dict] = []
        resp = _request(
            _make_app(guard, captured=captured),
            "POST",
            "/api/sessions/s1/messages",
            body={"agent": "agent-1", "content": "hi"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(guard.acquired), 1)
        self.assertEqual(guard.acquired[0][0], "agentscope:chat_running:user:anonymous")
        self.assertEqual(len(guard.released), 1)
        self.assertEqual(guard.acquired[0][1], guard.released[0][1])
        self.assertEqual(captured[0]["owner"], "main-agent")

    def test_throttled_returns_200_json_and_skips_downstream(self) -> None:
        guard = _FakeGuard(allow=False)
        captured: list[dict] = []
        resp = _request(
            _make_app(guard, captured=captured),
            "POST",
            "/api/sessions/s1/messages",
            body={"agent": "agent-1", "content": "hi"},
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        self.assertEqual(payload["status"], "throttled")
        self.assertEqual(payload["reason"], "user")
        self.assertIn("对话", payload["message"])
        self.assertIn("上限", payload["message"])
        self.assertEqual(captured, [])
        self.assertEqual(guard.released, [])

    def test_orchestration_header_binds_and_sets_workspace_owner(self) -> None:
        guard = _FakeGuard()
        captured: list[dict] = []
        bind_mock = AsyncMock()
        resp = _request(
            _make_app(guard, captured=captured),
            "POST",
            "/api/sessions/s1/messages",
            body={"orchestration": {"patternType": "DEBATE"}},
            headers={"X-Adp-Orchestration-Id": "INTENT.DEAL"},
            bind_mock=bind_mock,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(guard.acquired), 1)
        bind_mock.assert_awaited_once_with(
            user_id="",
            session_id="s1",
            target_type="orchestration",
            target_code="INTENT.DEAL",
            pool_class="business",
            pool_owner="orchestration:INTENT.DEAL",
        )
        self.assertEqual(
            captured[0]["owner"], "orchestration:INTENT.DEAL"
        )
        self.assertEqual(captured[0]["orchestration"], "INTENT.DEAL")
        self.assertEqual(current_orchestration_target(), "")

    def test_orchestration_without_header_uses_session_binding(self) -> None:
        guard = _FakeGuard()
        captured: list[dict] = []
        resp = _request(
            _make_app(guard, captured=captured),
            "POST",
            "/api/sessions/s1/messages",
            body={"orchestration": {"patternType": "DEBATE"}},
            bound=("orchestration", "INTENT.BOUND"),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(guard.acquired), 1)
        self.assertEqual(
            captured[0]["owner"], "orchestration:INTENT.BOUND"
        )

    def test_orchestration_without_header_or_binding_passes_unguarded(self) -> None:
        guard = _FakeGuard()
        captured: list[dict] = []
        resp = _request(
            _make_app(guard, captured=captured),
            "POST",
            "/api/sessions/s1/messages",
            body={"orchestration": {"patternType": "DEBATE"}},
            bound=None,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(guard.acquired, [])
        self.assertEqual(len(captured), 1)

    def test_session_create_binds_orchestration_target(self) -> None:
        guard = _FakeGuard()
        bind_mock = AsyncMock()
        resp = _request(
            _make_app(guard),
            "POST",
            "/api/sessions",
            body={"title": "t", "agentCode": "main-agent"},
            headers={
                "X-Adp-Orchestration-Id": "INTENT.DEAL",
                "X-User-ID": "alice",
            },
            bind_mock=bind_mock,
        )
        self.assertEqual(resp.status_code, 201)
        bind_mock.assert_awaited_once_with(
            user_id="alice",
            session_id="sess-new",
            target_type="orchestration",
            target_code="INTENT.DEAL",
            pool_class="business",
            pool_owner="orchestration:INTENT.DEAL",
        )
        self.assertEqual(guard.acquired, [])

    def test_session_create_binds_agent_target(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod

        guard = _FakeGuard()
        bind_mock = AsyncMock()
        affinity = AsyncMock(return_value=("business", "agent-1"))
        with patch.object(guard_mod, "resolve_pool_affinity", new=affinity):
            resp = _request(
                _make_app(guard),
                "POST",
                "/api/sessions",
                body={"title": "t", "agentCode": "agent-1"},
                headers={"X-User-ID": "alice"},
                bind_mock=bind_mock,
            )
        self.assertEqual(resp.status_code, 201)
        bind_mock.assert_awaited_once_with(
            user_id="alice",
            session_id="sess-new",
            target_type="agent",
            target_code="agent-1",
            pool_class="business",
            pool_owner="agent-1",
        )

    def test_session_delete_action_clears_target_binding(self) -> None:
        guard = _FakeGuard()
        clear_mock = AsyncMock()
        resp = _request(
            _make_app(guard),
            "POST",
            "/api/sessions/s1/action",
            body={"action": "delete"},
            clear_mock=clear_mock,
        )
        self.assertEqual(resp.status_code, 200)
        clear_mock.assert_awaited_once_with("s1")

    def test_session_update_action_keeps_target_binding(self) -> None:
        guard = _FakeGuard()
        clear_mock = AsyncMock()
        resp = _request(
            _make_app(guard),
            "POST",
            "/api/sessions/s1/action",
            body={"action": "update", "title": "new"},
            clear_mock=clear_mock,
        )
        self.assertEqual(resp.status_code, 200)
        clear_mock.assert_not_awaited()

    def test_streaming_response_not_cancelled_by_replay_receive(self) -> None:
        guard = _FakeGuard()
        resp = _request(
            _make_app(guard, multi_chunk=True),
            "POST",
            "/api/sessions/s1/messages",
            body={"agent": "agent-1", "content": "hi"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("data: first", resp.text)
        self.assertIn("data: second", resp.text)

    def test_downstream_error_releases_slot(self) -> None:
        guard = _FakeGuard()
        resp = _request(
            _make_app(guard, status=500),
            "POST",
            "/api/sessions/s1/messages",
            body={"agent": "agent-1", "content": "hi"},
        )
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(len(guard.released), 1)

    def test_redis_mode_202_keeps_slot_until_run_ends(self) -> None:
        guard = _FakeGuard(run_active=[True, True, False])
        import httpx

        async def run():
            app = _make_app(guard, status=202)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                resp = await client.post(
                    "/api/sessions/s1/messages",
                    json={"agent": "agent-1", "content": "hi"},
                )
                self.assertEqual(resp.status_code, 202)
                self.assertEqual(guard.released, [])
                await asyncio.wait_for(guard.release_event.wait(), timeout=2.0)
                self.assertEqual(len(guard.released), 1)

        with patch.object(
            session_targets,
            "resolve_session_target",
            new=AsyncMock(return_value=None),
        ), patch.object(
            session_targets, "bind_session_target", new=AsyncMock()
        ):
            asyncio.run(run())

    def test_non_chat_path_untouched(self) -> None:
        guard = _FakeGuard()
        resp = _request(
            _make_app(guard),
            "POST",
            "/api/sessions/s1/stream/cancel",
            body={"agent": "agent-1"},
        )
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(guard.acquired, [])


class _FakeRedis:
    def __init__(self, *, hashes: dict | None = None, eval_result="") -> None:
        self.hashes = hashes or {}
        self.eval_result = eval_result
        self.eval_calls: list[tuple] = []

    async def hget(self, key: str, field: str):
        return self.hashes.get(key, {}).get(field)

    async def eval(self, script: str, numkeys: int, *args):
        self.eval_calls.append((script, numkeys, args))
        return self.eval_result

    async def exists(self, key: str) -> int:
        return 0


def _slot(limit=3) -> ConcurrencySlot:
    return ConcurrencySlot(
        key="agentscope:chat_running:user:alice",
        limit=limit,
        member="m1",
    )


class GuardCoreTests(unittest.TestCase):
    def test_user_limit_reads_global_hot_layer(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import concurrency_config

        global_hash = {
            concurrency_config.FIELD_MAX_CONTAINERS: "80",
            concurrency_config.FIELD_DEBUG_CONTAINERS: "2",
            concurrency_config.FIELD_PER_USER_SESSIONS: "5",
        }
        redis = _FakeRedis(hashes={concurrency_config.GLOBAL_RUNTIME_KEY: global_hash})

        async def run():
            with patch.object(concurrency_config, "_redis", return_value=redis):
                guard = ChatConcurrencyGuard()
                return await guard.resolve("alice", "m1")

        slot = asyncio.run(run())
        self.assertEqual(slot.key, "agentscope:chat_running:user:alice")
        self.assertEqual(slot.limit, 5)

    def test_user_limit_fail_open_when_hot_layer_missing(self) -> None:
        async def run():
            guard = ChatConcurrencyGuard(redis_provider=lambda: _async(_FakeRedis()))
            return await guard.resolve("alice", "m1")

        # 热层缺失时 _default_global_values 回退配置默认（per_user=0 不限）
        slot = asyncio.run(run())
        self.assertIsInstance(slot.limit, int)

    def test_acquire_uses_single_dimension_lua(self) -> None:
        redis = _FakeRedis()
        slot = _slot()

        async def run():
            guard = ChatConcurrencyGuard(redis_provider=lambda: _async(redis))
            allowed = await guard.acquire(slot)
            redis.eval_result = "user"
            denied = await guard.acquire(slot)
            return allowed, denied

        allowed, denied = asyncio.run(run())
        self.assertIsNone(allowed)
        self.assertEqual(denied, "user")
        script, numkeys, args = redis.eval_calls[0]
        self.assertIn("ZREMRANGEBYSCORE", script)
        self.assertEqual(numkeys, 1)
        self.assertEqual(args[0], slot.key)
        self.assertEqual(args[-1], slot.limit)

    def test_acquire_fail_open_when_redis_unavailable(self) -> None:
        async def run():
            guard = ChatConcurrencyGuard(redis_provider=lambda: _async(None))
            return await guard.acquire(_slot())

        self.assertIsNone(asyncio.run(run()))

    def test_zero_limit_skips_slot_in_lua(self) -> None:
        redis = _FakeRedis()
        slot = _slot(limit=0)

        async def run():
            guard = ChatConcurrencyGuard(redis_provider=lambda: _async(redis))
            return await guard.acquire(slot)

        self.assertIsNone(asyncio.run(run()))
        self.assertEqual(redis.eval_calls[0][2][-1], 0)


async def _async(value):
    return value


class PoolAffinityTests(unittest.TestCase):
    def test_unpublished_agent_uses_debug_pool(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod
        from bocomadp.adapters.bocomagent.concurrency import concurrency_config

        async def run():
            with patch.object(
                concurrency_config,
                "is_agent_approved",
                new=AsyncMock(return_value=False),
            ):
                return await guard_mod.resolve_pool_affinity(
                    "agent", "draft-agent", "alice"
                )

        pool_class, pool_owner = asyncio.run(run())
        self.assertEqual(pool_class, "debug")
        self.assertEqual(pool_owner, "debug")

    def test_published_agent_uses_business_pool(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod
        from bocomadp.adapters.bocomagent.concurrency import concurrency_config

        async def run():
            with patch.object(
                concurrency_config,
                "is_agent_approved",
                new=AsyncMock(return_value=True),
            ):
                return await guard_mod.resolve_pool_affinity(
                    "agent", "prod-agent", "alice"
                )

        pool_class, pool_owner = asyncio.run(run())
        self.assertEqual(pool_class, "business")
        self.assertEqual(pool_owner, "prod-agent")

    def test_production_workbench_uses_business_pool(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod

        with patch.dict(os.environ, {"ENV": "prd"}):
            pool_class, pool_owner = asyncio.run(
                guard_mod.resolve_pool_affinity(
                    "agent", "_agent-creator", "alice"
                )
            )
        self.assertEqual(pool_class, "business")
        self.assertEqual(pool_owner, "_agent-creator")

    def test_orchestration_uses_business_pool(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod

        pool_class, pool_owner = asyncio.run(
            guard_mod.resolve_pool_affinity(
                "orchestration", "TASK.DECOMPOSE", "alice"
            )
        )
        self.assertEqual(pool_class, "business")
        self.assertEqual(pool_owner, "orchestration:TASK.DECOMPOSE")

    def test_debug_pool_owner_is_global_shared(self) -> None:
        # 调试池 owner 不随用户变化，全局共享一个配额分组。
        from bocomadp.adapters.bocomagent.concurrency.concurrency_target import (
            debug_pool_owner,
        )

        self.assertEqual(debug_pool_owner("alice"), "debug")
        self.assertEqual(debug_pool_owner("bob"), "debug")


if __name__ == "__main__":
    unittest.main()
