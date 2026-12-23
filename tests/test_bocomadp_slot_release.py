"""run 期 workspace 活跃标记中间件测试（不依赖真实集群）。"""

from __future__ import annotations

import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bocomadp.adapters.bocomagent.workspace.slot_release import SlotReleaseMiddleware


class _FakeWorkspace:
    def __init__(self, heartbeat_interval: float = 0.0) -> None:
        self.refreshed = 0
        self.active: bool | None = None
        self.refresh_heartbeat_interval = heartbeat_interval

    def set_run_active(self, active: bool) -> None:
        self.active = active

    async def refresh_active(self) -> None:
        self.refreshed += 1


class SlotReleaseMiddlewareTests(unittest.TestCase):
    def test_marks_active_around_run_and_cleans_up(self) -> None:
        ws = _FakeWorkspace()

        async def run() -> list[str]:
            mw = SlotReleaseMiddleware(session_id="s1")
            with patch.object(mw, "_workspace", return_value=ws):

                async def next_handler(**_kwargs):
                    self.assertEqual(ws.active, True)
                    yield "a"
                    yield "b"

                return [
                    item
                    async for item in mw.on_reply(
                        SimpleNamespace(), {}, next_handler
                    )
                ]

        self.assertEqual(asyncio.run(run()), ["a", "b"])
        self.assertEqual(ws.active, False)
        self.assertEqual(ws.refreshed, 2)  # run 开始 + 结束各刷一次

    def test_finally_cleans_up_on_generator_error(self) -> None:
        ws = _FakeWorkspace()

        async def run() -> None:
            mw = SlotReleaseMiddleware(session_id="s1")
            with patch.object(mw, "_workspace", return_value=ws):

                async def next_handler(**_kwargs):
                    self.assertEqual(ws.active, True)
                    yield "a"
                    raise RuntimeError("boom")

                gen = mw.on_reply(SimpleNamespace(), {}, next_handler)
                try:
                    async for _ in gen:
                        pass
                except RuntimeError:
                    pass

        asyncio.run(run())
        self.assertEqual(ws.active, False)

    def test_refresh_active_touches_slot_ledger(self) -> None:
        ws = _FakeWorkspace()
        touched: list[str] = []

        async def fake_touch(session_id: str) -> None:
            touched.append(session_id)

        mw = SlotReleaseMiddleware(session_id="s1")
        with patch(
            "bocomadp.adapters.bocomagent.session_slot."
            "session_slot_workspace.touch_session_slot",
            new=fake_touch,
        ):
            asyncio.run(mw._refresh_active(ws))
        self.assertEqual(touched, ["s1"])
        self.assertEqual(ws.refreshed, 1)

    def test_no_workspace_degrades_to_noop(self) -> None:
        async def run() -> list[str]:
            mw = SlotReleaseMiddleware(session_id="s1")
            with patch.object(mw, "_workspace", return_value=None):

                async def next_handler(**_kwargs):
                    yield "ok"

                return [
                    item
                    async for item in mw.on_reply(
                        SimpleNamespace(), {}, next_handler
                    )
                ]

        self.assertEqual(asyncio.run(run()), ["ok"])

    def test_heartbeat_started_and_stopped(self) -> None:
        ws = _FakeWorkspace(heartbeat_interval=0.01)

        async def run() -> None:
            mw = SlotReleaseMiddleware(session_id="s1")
            with patch.object(mw, "_workspace", return_value=ws):

                async def next_handler(**_kwargs):
                    await asyncio.sleep(0.03)
                    yield "a"

                async for _ in mw.on_reply(
                    SimpleNamespace(), {}, next_handler
                ):
                    pass

        asyncio.run(run())
        self.assertEqual(ws.active, False)
        # 开始 + 心跳若干次 + 结束；至少 3 次说明心跳确实跑过
        self.assertGreaterEqual(ws.refreshed, 3)


class SlotReleaseInstallationTests(unittest.TestCase):
    def test_install_appends_per_session_middleware_idempotently(self) -> None:
        try:
            from bocomagent.executor.tools import middleware_registry as reg
            from bocomadp.adapters.bocomagent.workspace import workspace_k8s as w
        except ImportError:  # pragma: no cover
            self.skipTest("SDK 不可用")

        real_build = reg.build_agent_middlewares
        base_mw = object()
        calls: list[tuple] = []

        def fake_build(agent_code, ctx):
            calls.append((agent_code, ctx))
            return [base_mw]

        try:
            with patch.dict(os.environ, {"WORKSPACE_BACKEND": "k8s"}):
                reg.build_agent_middlewares = fake_build
                w._install_slot_release_middleware()
                wrapped = reg.build_agent_middlewares

                built = wrapped("agent-1", SimpleNamespace(session_id="s9"))
                built_no_session = wrapped("agent-1", SimpleNamespace())
                self.assertEqual(built[:1], [base_mw])
                self.assertEqual(len(built), 2)
                self.assertIsInstance(built[-1], SlotReleaseMiddleware)
                self.assertEqual(built[-1]._session_id, "s9")
                # 无 session_id 不追加
                self.assertEqual(built_no_session, [base_mw])

                # 二次 install 不重复包装
                w._install_slot_release_middleware()
                self.assertIs(reg.build_agent_middlewares, wrapped)
                self.assertEqual(len(calls), 2)
        finally:
            reg.build_agent_middlewares = real_build


if __name__ == "__main__":
    unittest.main()
