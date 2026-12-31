"""会话入口守卫测试：目标识别、会话绑定、编排上下文、调试态调用隔离。"""

from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

from bocomadp.adapters.bocomagent.concurrency import session_targets
from bocomadp.adapters.bocomagent.concurrency.chat_concurrency_guard import (
    ChatConcurrencyGuardMiddleware,
    extract_target,
)
from bocomadp.adapters.bocomagent.concurrency.concurrency_target import (
    current_orchestration_target,
    workspace_owner_key,
)
from bocomadp.adapters.bocomagent.scene_code import current_scene_code


def _make_app(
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
                "scene_code": current_scene_code(),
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

    app.add_middleware(ChatConcurrencyGuardMiddleware)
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
        scope = {"headers": [(b"x-adp-orchestration-id", b"INTENT.DEAL")]}
        self.assertEqual(
            extract_target(body, scope), ("orchestration", "INTENT.DEAL")
        )

    def test_no_target(self) -> None:
        self.assertIsNone(extract_target({"content": "hi"}, {"headers": []}))


class GuardMiddlewareTests(unittest.TestCase):
    def setUp(self) -> None:
        self._publish_patch = patch(
            "bocomadp.products.market.is_target_published",
            new=AsyncMock(return_value=True),
        )
        self._publish_patch.start()

    def tearDown(self) -> None:
        self._publish_patch.stop()

    def test_agent_request_passes_through(self) -> None:
        captured: list[dict] = []
        resp = _request(
            _make_app(captured=captured),
            "POST",
            "/api/sessions/s1/messages",
            body={"agent": "agent-1", "content": "hi"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(captured[0]["owner"], "main-agent")

    def test_orchestration_header_binds_and_sets_workspace_owner(self) -> None:
        captured: list[dict] = []
        bind_mock = AsyncMock()
        resp = _request(
            _make_app(captured=captured),
            "POST",
            "/api/sessions/s1/messages",
            body={"orchestration": {"patternType": "DEBATE"}},
            headers={"X-Adp-Orchestration-Id": "INTENT.DEAL"},
            bind_mock=bind_mock,
        )
        self.assertEqual(resp.status_code, 200)
        bind_mock.assert_awaited_once_with(
            user_id="",
            session_id="s1",
            target_type="orchestration",
            target_code="INTENT.DEAL",
            pool_class="business",
            pool_owner="orchestration:INTENT.DEAL",
        )
        self.assertEqual(captured[0]["owner"], "orchestration:INTENT.DEAL")
        self.assertEqual(captured[0]["orchestration"], "INTENT.DEAL")
        self.assertEqual(current_orchestration_target(), "")

    def test_orchestration_without_header_uses_session_binding(self) -> None:
        captured: list[dict] = []
        resp = _request(
            _make_app(captured=captured),
            "POST",
            "/api/sessions/s1/messages",
            body={"orchestration": {"patternType": "DEBATE"}},
            bound=("orchestration", "INTENT.BOUND"),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(captured[0]["owner"], "orchestration:INTENT.BOUND")

    def test_orchestration_without_header_or_binding_passes_unguarded(self) -> None:
        captured: list[dict] = []
        resp = _request(
            _make_app(captured=captured),
            "POST",
            "/api/sessions/s1/messages",
            body={"orchestration": {"patternType": "DEBATE"}},
            bound=None,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(captured), 1)

    def test_chat_binds_target_scene_code_for_request(self) -> None:
        captured: list[dict] = []
        with patch(
            "bocomadp.adapters.bocomagent.concurrency.chat_concurrency_guard."
            "resolve_target_scene_code",
            new=AsyncMock(return_value="P_AGENT"),
        ):
            resp = _request(
                _make_app(captured=captured),
                "POST",
                "/api/sessions/s1/messages",
                body={"agent": "agent-1", "content": "hi"},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(captured[0]["scene_code"], "P_AGENT")
        self.assertEqual(current_scene_code(), "")

    def test_session_create_binds_orchestration_target(self) -> None:
        bind_mock = AsyncMock()
        resp = _request(
            _make_app(),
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

    def test_session_create_binds_agent_target(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod

        bind_mock = AsyncMock()
        affinity = AsyncMock(return_value=("business", "agent-1"))
        with patch.object(guard_mod, "resolve_pool_affinity", new=affinity):
            resp = _request(
                _make_app(),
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

    def test_debug_session_create_uses_debug_pool_for_published_agent(self) -> None:
        bind_mock = AsyncMock()
        with patch(
            "bocomadp.products.identity.is_reviewer",
            new=AsyncMock(return_value=False),
        ), patch(
            "bocomadp.services.agent_service.AgentService.get_agent",
            new=AsyncMock(return_value={"agent_code": "agent-1", "created_by": "alice"}),
        ):
            resp = _request(
                _make_app(),
                "POST",
                "/api/sessions?User=alice",
                body={"title": "t", "agentCode": "agent-1"},
                headers={
                    "X-User-ID": "alice",
                    "X-Adp-Session-Mode": "debug",
                },
                bind_mock=bind_mock,
            )
        self.assertEqual(resp.status_code, 201)
        bind_mock.assert_awaited_once_with(
            user_id="alice",
            session_id="sess-new",
            target_type="agent",
            target_code="agent-1",
            pool_class="debug",
            pool_owner="debug",
        )

    def test_debug_session_create_requires_owner(self) -> None:
        bind_mock = AsyncMock()
        with patch(
            "bocomadp.services.agent_service.AgentService.get_agent",
            new=AsyncMock(return_value={"agent_code": "agent-1", "created_by": "bob"}),
        ):
            resp = _request(
                _make_app(),
                "POST",
                "/api/sessions?User=alice",
                body={"title": "t", "agentCode": "agent-1"},
                headers={
                    "X-User-ID": "alice",
                    "X-Adp-Session-Mode": "debug",
                },
                bind_mock=bind_mock,
            )
        self.assertEqual(resp.status_code, 403)
        bind_mock.assert_not_awaited()

    def test_debug_orchestration_create_uses_debug_pool(self) -> None:
        bind_mock = AsyncMock()
        with patch(
            "bocomadp.products.identity.is_reviewer",
            new=AsyncMock(return_value=False),
        ), patch(
            "bocomadp.products.orchestration.OrchestrationService.owner_of",
            new=AsyncMock(return_value="alice"),
        ):
            resp = _request(
                _make_app(),
                "POST",
                "/api/sessions?User=alice",
                body={"orchestration": {"patternType": "TODO_LIST"}},
                headers={
                    "X-Adp-Orchestration-Id": "TASK.DECOMPOSE",
                    "X-Adp-Session-Mode": "debug",
                    "X-User-ID": "alice",
                },
                bind_mock=bind_mock,
            )
        self.assertEqual(resp.status_code, 201)
        bind_mock.assert_awaited_once_with(
            user_id="alice",
            session_id="sess-new",
            target_type="orchestration",
            target_code="TASK.DECOMPOSE",
            pool_class="debug",
            pool_owner="debug",
        )

    def test_session_delete_action_clears_target_binding(self) -> None:
        clear_mock = AsyncMock()
        resp = _request(
            _make_app(),
            "POST",
            "/api/sessions/s1/action",
            body={"action": "delete"},
            clear_mock=clear_mock,
        )
        self.assertEqual(resp.status_code, 200)
        clear_mock.assert_awaited_once_with("s1")

    def test_session_update_action_keeps_target_binding(self) -> None:
        clear_mock = AsyncMock()
        resp = _request(
            _make_app(),
            "POST",
            "/api/sessions/s1/action",
            body={"action": "update", "title": "new"},
            clear_mock=clear_mock,
        )
        self.assertEqual(resp.status_code, 200)
        clear_mock.assert_not_awaited()

    def test_streaming_response_not_cancelled_by_replay_receive(self) -> None:
        resp = _request(
            _make_app(multi_chunk=True),
            "POST",
            "/api/sessions/s1/messages",
            body={"agent": "agent-1", "content": "hi"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("data: first", resp.text)
        self.assertIn("data: second", resp.text)

    def test_non_chat_path_untouched(self) -> None:
        resp = _request(
            _make_app(),
            "POST",
            "/api/sessions/s1/stream/cancel",
            body={"agent": "agent-1"},
        )
        self.assertEqual(resp.status_code, 404)


class PoolAffinityTests(unittest.TestCase):
    def test_unpublished_agent_uses_debug_pool(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod

        with patch(
            "bocomadp.products.market.is_target_published",
            new=AsyncMock(return_value=False),
        ):
            pool_class, pool_owner = asyncio.run(
                guard_mod.resolve_pool_affinity(
                    "agent", "draft-agent", "alice"
                )
            )
        self.assertEqual(pool_class, "debug")
        self.assertEqual(pool_owner, "debug")

    def test_published_agent_uses_business_pool(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod

        with patch(
            "bocomadp.products.market.is_target_published",
            new=AsyncMock(return_value=True),
        ):
            pool_class, pool_owner = asyncio.run(
                guard_mod.resolve_pool_affinity(
                    "agent", "prod-agent", "alice"
                )
            )
        self.assertEqual(pool_class, "business")
        self.assertEqual(pool_owner, "prod-agent")

    def test_debug_session_always_uses_debug_pool(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod

        with patch(
            "bocomadp.products.market.is_target_published",
            new=AsyncMock(return_value=True),
        ):
            pool_class, pool_owner = asyncio.run(
                guard_mod.resolve_pool_affinity(
                    "agent", "prod-agent", "alice", session_mode="debug"
                )
            )
        self.assertEqual(pool_class, "debug")
        self.assertEqual(pool_owner, "debug")

    def test_workbench_uses_debug_pool(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod

        with patch.dict(os.environ, {"ENV": "prd"}):
            pool_class, pool_owner = asyncio.run(
                guard_mod.resolve_pool_affinity(
                    "agent", "_agent-creator", "alice"
                )
            )
        self.assertEqual(pool_class, "debug")
        self.assertEqual(pool_owner, "debug")

    def test_published_orchestration_uses_business_pool(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod

        with patch(
            "bocomadp.products.market.is_target_published",
            new=AsyncMock(return_value=True),
        ):
            pool_class, pool_owner = asyncio.run(
                guard_mod.resolve_pool_affinity(
                    "orchestration", "TASK.DECOMPOSE", "alice"
                )
            )
        self.assertEqual(pool_class, "business")
        self.assertEqual(pool_owner, "orchestration:TASK.DECOMPOSE")

    def test_unpublished_orchestration_uses_debug_pool(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod

        with patch(
            "bocomadp.products.market.is_target_published",
            new=AsyncMock(return_value=False),
        ):
            pool_class, pool_owner = asyncio.run(
                guard_mod.resolve_pool_affinity(
                    "orchestration", "TASK.DECOMPOSE", "alice"
                )
            )
        self.assertEqual(pool_class, "debug")
        self.assertEqual(pool_owner, "debug")

    def test_debug_orchestration_uses_debug_pool(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import chat_concurrency_guard as guard_mod

        with patch(
            "bocomadp.products.market.is_target_published",
            new=AsyncMock(return_value=True),
        ):
            pool_class, pool_owner = asyncio.run(
                guard_mod.resolve_pool_affinity(
                    "orchestration", "TASK.DECOMPOSE", "alice",
                    session_mode="debug",
                )
            )
        self.assertEqual(pool_class, "debug")
        self.assertEqual(pool_owner, "debug")

    def test_debug_pool_owner_is_global_shared(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency.concurrency_target import (
            debug_pool_owner,
        )

        self.assertEqual(debug_pool_owner("alice"), "debug")
        self.assertEqual(debug_pool_owner("bob"), "debug")


class DebugAccessTests(unittest.TestCase):
    """调试态智能体不能被外部接口直接调用。"""

    def setUp(self) -> None:
        self._patches = [
            patch(
                "bocomadp.products.market.is_target_published",
                new=AsyncMock(return_value=False),
            ),
            patch(
                "bocomadp.products.identity.is_reviewer",
                new=AsyncMock(side_effect=lambda user: user in ("admin", "reviewer")),
            ),
            patch(
                "bocomadp.services.agent_service.AgentService.get_agent",
                new=AsyncMock(return_value={"agent_code": "dev_agent", "created_by": "owner"}),
            ),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()

    def test_builtin_agent_requires_authenticated_debug_access(self) -> None:
        captured: list[dict] = []
        resp = _request(
            _make_app(captured=captured),
            "POST",
            "/api/sessions",
            body={"agentCode": "_agent-creator"},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(captured, [])

    def test_builtin_agent_authenticated_user_uses_debug_pool(self) -> None:
        captured: list[dict] = []
        bind_mock = AsyncMock()
        resp = _request(
            _make_app(captured=captured),
            "POST",
            "/api/sessions?User=alice",
            body={"agentCode": "_agent-creator"},
            bind_mock=bind_mock,
        )
        self.assertEqual(resp.status_code, 201)
        bind_mock.assert_awaited_once_with(
            user_id="",
            session_id="sess-new",
            target_type="agent",
            target_code="_agent-creator",
            pool_class="debug",
            pool_owner="debug",
        )

    def test_ops_assistant_regular_user_allowed(self) -> None:
        captured: list[dict] = []
        bind_mock = AsyncMock()
        resp = _request(
            _make_app(captured=captured),
            "POST",
            "/api/sessions?User=alice",
            body={"agentCode": "_ops-assistant"},
            bind_mock=bind_mock,
        )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(len(captured), 1)
        bind_mock.assert_awaited_once_with(
            user_id="",
            session_id="sess-new",
            target_type="agent",
            target_code="_ops-assistant",
            pool_class="debug",
            pool_owner="debug",
        )

    def test_ops_assistant_reviewer_allowed(self) -> None:
        captured: list[dict] = []
        bind_mock = AsyncMock()
        resp = _request(
            _make_app(captured=captured),
            "POST",
            "/api/sessions?User=reviewer",
            body={"agentCode": "_ops-assistant"},
            bind_mock=bind_mock,
        )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(len(captured), 1)
        bind_mock.assert_awaited_once_with(
            user_id="",
            session_id="sess-new",
            target_type="agent",
            target_code="_ops-assistant",
            pool_class="debug",
            pool_owner="debug",
        )

    def test_ops_assistant_regular_user_message_allowed(self) -> None:
        captured: list[dict] = []
        resp = _request(
            _make_app(captured=captured),
            "POST",
            "/api/sessions/s1/messages?User=alice",
            body={"agent": "_ops-assistant", "content": "智能体超时"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(captured), 1)

    def test_external_session_create_rejected(self) -> None:
        captured: list[dict] = []
        resp = _request(
            _make_app(captured=captured),
            "POST",
            "/api/sessions",
            body={"agentCode": "dev_agent"},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(captured, [])

    def test_external_message_rejected(self) -> None:
        captured: list[dict] = []
        resp = _request(
            _make_app(captured=captured),
            "POST",
            "/api/sessions/s1/messages",
            body={"agent": "dev_agent", "content": "hi"},
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(captured, [])

    def test_owner_debug_window_allowed(self) -> None:
        captured: list[dict] = []
        resp = _request(
            _make_app(captured=captured),
            "POST",
            "/api/sessions/s1/messages?User=owner",
            body={"agent": "dev_agent", "content": "hi"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(captured), 1)

    def test_admin_debug_window_allowed(self) -> None:
        resp = _request(
            _make_app(),
            "POST",
            "/api/sessions?User=admin",
            body={"agentCode": "dev_agent"},
        )
        self.assertEqual(resp.status_code, 201)

    def test_other_authenticated_user_rejected(self) -> None:
        resp = _request(
            _make_app(),
            "POST",
            "/api/sessions/s1/messages?User=other",
            body={"agent": "dev_agent", "content": "hi"},
        )
        self.assertEqual(resp.status_code, 403)

    def test_debug_bound_session_keeps_owner_check_after_publish(self) -> None:
        with patch(
            "bocomadp.products.market.is_target_published",
            new=AsyncMock(return_value=True),
        ), patch.object(
            session_targets,
            "resolve_pool_class",
            new=AsyncMock(return_value="debug"),
        ):
            resp = _request(
                _make_app(),
                "POST",
                "/api/sessions/s1/messages?User=other",
                body={"agent": "dev_agent", "content": "hi"},
            )
        self.assertEqual(resp.status_code, 403)
