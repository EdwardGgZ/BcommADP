"""运行期预警探针件测试：首 token 延迟、loop 进度/超限、工具失败与 fail-open。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

try:  # 运行环境缺少 agentscope 时跳过（纯管理端环境）
    from middlewares import alert_probe
except Exception:  # noqa: BLE001 - pragma: no cover
    alert_probe = None


class _FakeSignals:
    KIND_LOOP_UTILIZATION = "loop_utilization"
    KIND_LOOP_EXCEEDED = "loop_exceeded"
    KIND_FIRST_TOKEN_LATENCY_MS = "first_token_latency_ms"
    KIND_TOOL_CALL_FAILED = "tool_call_failed"

    def __init__(self) -> None:
        self.counters: list[tuple[str, str]] = []
        self.gauges: list[tuple[str, float, str]] = []

    def emit_counter(self, kind: str, *, scope: str = "", amount: float = 1.0):
        self.counters.append((kind, scope))

    def emit_gauge(self, kind: str, value: float, *, scope: str = ""):
        self.gauges.append((kind, value, scope))


def _ctx(agent_code: str = "agent-1", session_id: str = "s1"):
    return SimpleNamespace(
        agent_code=agent_code, session_id=session_id, user_id="u1"
    )


def _agent(cur_iter: int = 3, max_iters: int = 50):
    return SimpleNamespace(
        state=SimpleNamespace(cur_iter=cur_iter),
        react_config=SimpleNamespace(max_iters=max_iters),
    )


@unittest.skipIf(alert_probe is None, "agentscope 不可用，跳过运行期探针件测试")
class AlertProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.signals = _FakeSignals()
        patcher = patch.object(
            alert_probe, "_signals", new=lambda: self.signals
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.middleware = alert_probe.build(_ctx(), {"enabled": True})

    def test_on_reply_records_first_token_and_loop_progress(self) -> None:
        events = [
            SimpleNamespace(type="REPLY_START"),
            SimpleNamespace(type="TEXT_BLOCK_DELTA"),
            SimpleNamespace(type="REPLY_END", finished_reason="completed"),
        ]

        async def next_handler(**_kwargs):
            for event in events:
                yield event

        async def run():
            return [
                item
                async for item in self.middleware.on_reply(
                    _agent(), {}, next_handler
                )
            ]

        items = asyncio.run(run())
        self.assertEqual(items, events)  # 事件原样转发
        kinds = [kind for kind, _scope, _ in self.signals.gauges]
        self.assertIn("first_token_latency_ms", kinds)
        self.assertIn("loop_utilization", kinds)
        self.assertEqual(self.signals.counters, [])

    def test_on_reply_records_exceed_max_iters(self) -> None:
        events = [
            SimpleNamespace(type="TEXT_BLOCK_DELTA"),
            SimpleNamespace(type="REPLY_END", finished_reason="exceed_max_iters"),
        ]

        async def next_handler(**_kwargs):
            for event in events:
                yield event

        async def run():
            return [
                item
                async for item in self.middleware.on_reply(
                    _agent(), {}, next_handler
                )
            ]

        asyncio.run(run())
        self.assertIn(
            ("loop_exceeded", "agent:agent-1"), self.signals.counters
        )

    def test_on_reply_counts_exceed_max_iters_once(self) -> None:
        """SDK 同时发 ExceedMaxItersEvent 与 ReplyEndEvent，一次超限只计一次。"""
        events = [
            SimpleNamespace(type="EXCEED_MAX_ITERS"),
            SimpleNamespace(type="REPLY_END", finished_reason="exceed_max_iters"),
        ]

        async def next_handler(**_kwargs):
            for event in events:
                yield event

        async def run():
            return [
                item
                async for item in self.middleware.on_reply(_agent(), {}, next_handler)
            ]

        asyncio.run(run())
        exceeded = [
            item for item in self.signals.counters if item[0] == "loop_exceeded"
        ]
        self.assertEqual(len(exceeded), 1)

    def test_loop_progress_emitted_once_per_reply(self) -> None:
        """流式增量不逐事件上报 loop 进度，每个 reply 只上报一次。"""
        events = [
            SimpleNamespace(type="TEXT_BLOCK_DELTA"),
            SimpleNamespace(type="TEXT_BLOCK_DELTA"),
            SimpleNamespace(type="TEXT_BLOCK_DELTA"),
            SimpleNamespace(type="REPLY_END", finished_reason="completed"),
        ]

        async def next_handler(**_kwargs):
            for event in events:
                yield event

        async def run():
            return [
                item
                async for item in self.middleware.on_reply(_agent(), {}, next_handler)
            ]

        asyncio.run(run())
        progress = [
            item for item in self.signals.gauges if item[0] == "loop_utilization"
        ]
        self.assertEqual(len(progress), 1)

    def test_on_acting_records_tool_failure_and_reraises(self) -> None:
        async def next_handler(**_kwargs):
            raise RuntimeError("tool boom")
            yield  # pragma: no cover

        async def run():
            async for _ in self.middleware.on_acting(
                _agent(),
                {"tool_call": SimpleNamespace(name="query_ticket")},
                next_handler,
            ):
                pass

        with self.assertRaises(RuntimeError):
            asyncio.run(run())
        self.assertIn(
            ("tool_call_failed", "agent:agent-1:tool:query_ticket"),
            self.signals.counters,
        )

    def test_on_acting_success_emits_nothing(self) -> None:
        async def next_handler(**_kwargs):
            yield SimpleNamespace(type="TOOL_RESULT_END")

        async def run():
            return [
                item
                async for item in self.middleware.on_acting(
                    _agent(),
                    {"tool_call": SimpleNamespace(name="ok_tool")},
                    next_handler,
                )
            ]

        items = asyncio.run(run())
        self.assertEqual(len(items), 1)
        self.assertEqual(self.signals.counters, [])

    def test_missing_loop_config_is_ignored(self) -> None:
        agent = SimpleNamespace(state=None, react_config=None)

        async def next_handler(**_kwargs):
            yield SimpleNamespace(type="TEXT_BLOCK_DELTA")

        async def run():
            return [
                item
                async for item in self.middleware.on_reply(
                    agent, {}, next_handler
                )
            ]

        asyncio.run(run())
        self.assertNotIn(
            "loop_utilization", [kind for kind, _, _ in self.signals.gauges]
        )

    def test_signals_unavailable_is_fail_open(self) -> None:
        with patch.object(alert_probe, "_signals", new=lambda: None):
            middleware = alert_probe.build(_ctx(), {})

            async def next_handler(**_kwargs):
                yield SimpleNamespace(type="TEXT_BLOCK_DELTA")

            async def run():
                return [
                    item
                    async for item in middleware.on_reply(
                        _agent(), {}, next_handler
                    )
                ]

            items = asyncio.run(run())
        self.assertEqual(len(items), 1)

    def test_disabled_emits_nothing(self) -> None:
        middleware = alert_probe.build(_ctx(), {"enabled": False})

        async def next_handler(**_kwargs):
            yield SimpleNamespace(type="TEXT_BLOCK_DELTA")

        async def run():
            return [
                item
                async for item in middleware.on_reply(_agent(), {}, next_handler)
            ]

        asyncio.run(run())
        self.assertEqual(self.signals.gauges, [])
        self.assertEqual(self.signals.counters, [])

    def test_validate_params_rejects_non_bool(self) -> None:
        with self.assertRaises(ValueError):
            alert_probe.validate_params({"enabled": "yes"})
        alert_probe.validate_params({"enabled": True})


if __name__ == "__main__":
    unittest.main()
