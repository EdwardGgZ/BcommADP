"""历史 tool_call 参数自愈中间件测试。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agentscope.message import Msg, ToolCallBlock, ToolResultBlock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
from middlewares import tool_call_repair  # noqa: E402


class RepairInputTests(unittest.TestCase):
    def test_ok_keeps_exact_bytes(self) -> None:
        raw = '{"a": 1, "b": "中文"}'
        self.assertEqual(tool_call_repair.repair_tool_call_input(raw), (raw, "ok"))

    def test_empty_like_normalized(self) -> None:
        for raw in ("", "  ", "null", "None"):
            self.assertEqual(
                tool_call_repair.repair_tool_call_input(raw), ("{}", "empty")
            )

    def test_truncated_json_repaired(self) -> None:
        fixed, verdict = tool_call_repair.repair_tool_call_input('{"a": 1, "b":')
        self.assertEqual(verdict, "repaired")
        self.assertEqual(fixed, '{"a": 1, "b": ""}')

    def test_unrepairable(self) -> None:
        self.assertEqual(
            tool_call_repair.repair_tool_call_input('{"'), (None, "unrepairable")
        )
        self.assertEqual(
            tool_call_repair.repair_tool_call_input("[1, 2]"), (None, "unrepairable")
        )


class ToolCallRepairMiddlewareTests(unittest.TestCase):
    def test_on_model_call_repairs_and_writes_back(self) -> None:
        call = ToolCallBlock(id="c1", name="echo", input='{"text": "hi", "x":')
        result = ToolResultBlock(id="c1", name="echo", output="ok")
        # SDK 的 append_context 把 tool_call 与 tool_result 放在同一 assistant 消息中
        assistant_msg = Msg(name="assistant", role="assistant", content=[call, result])
        agent = SimpleNamespace(state=SimpleNamespace(context=[assistant_msg]))
        mw = tool_call_repair.build(SimpleNamespace(agent_code="a1"), {})
        seen: dict = {}

        async def next_handler(**kwargs):
            seen.update(kwargs)
            return "done"

        async def run() -> str:
            return await mw.on_model_call(
                agent, {"messages": [assistant_msg]}, next_handler
            )

        self.assertEqual(asyncio.run(run()), "done")
        self.assertEqual(call.input, '{"text": "hi", "x": ""}')
        self.assertEqual(seen["messages"][0].content[0].input, '{"text": "hi", "x": ""}')
        self.assertEqual(seen["messages"][0].content[1].id, "c1")

    def test_unrepairable_pair_dropped_only_in_send_copy(self) -> None:
        call = ToolCallBlock(id="c2", name="echo", input='{"')
        result = ToolResultBlock(id="c2", name="echo", output="ok")
        good = ToolCallBlock(id="c3", name="echo", input='{"text": "ok"}')
        assistant_msg = Msg(
            name="assistant", role="assistant", content=[call, result, good]
        )
        agent = SimpleNamespace(state=SimpleNamespace(context=[assistant_msg]))
        mw = tool_call_repair.build(SimpleNamespace(agent_code="a1"), {})
        seen: dict = {}

        async def next_handler(**kwargs):
            seen.update(kwargs)
            return "done"

        asyncio.run(
            mw.on_model_call(agent, {"messages": [assistant_msg]}, next_handler)
        )
        self.assertEqual([b.id for b in seen["messages"][0].content], ["c3"])
        # 持久化上下文不变，仅发送副本剔除
        self.assertEqual(len(agent.state.context), 1)
        self.assertEqual(len(assistant_msg.content), 3)

    def test_switch_disables_repair(self) -> None:
        call = ToolCallBlock(id="c4", name="echo", input='{"a":')
        msg = Msg(name="assistant", role="assistant", content=[call])
        agent = SimpleNamespace(state=SimpleNamespace(context=[msg]))
        mw = tool_call_repair.build(SimpleNamespace(agent_code="a1"), {})
        input_kwargs = {"messages": [msg]}

        async def next_handler(**kwargs):
            self.assertIs(kwargs["messages"], input_kwargs["messages"])
            return "done"

        with patch.dict("os.environ", {"ADP_TOOL_CALL_REPAIR": "0"}):
            self.assertEqual(
                asyncio.run(mw.on_model_call(agent, input_kwargs, next_handler)),
                "done",
            )
        self.assertEqual(call.input, '{"a":')


if __name__ == "__main__":
    unittest.main()
