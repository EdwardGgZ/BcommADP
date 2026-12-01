"""技能/工具绑定服务单元测试。"""

from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

import httpx

from bocomadp import (
    ManageClient,
    SdkAdapterSettings,
    SkillService,
    ToolService,
)

SETTINGS = SdkAdapterSettings(base_url="http://sdk.test")


class TestBindingServices(unittest.TestCase):
    def test_skill_bind_and_unbind_paths(self) -> None:
        calls: list[tuple[str, str, dict[str, Any] | None]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            payload = (
                json.loads(request.content) if request.content else None
            )
            calls.append((request.method, str(request.url), payload))
            return httpx.Response(200, json={"ok": True})

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as http_client:
                service = SkillService(ManageClient(SETTINGS, http_client))
                await service.bind("agent-1", "skill-a", "技能A")
                await service.unbind("agent-1", "skill-a")

        asyncio.run(run())

        self.assertEqual(calls[0][0], "POST")
        self.assertEqual(
            calls[0][1], "http://sdk.test/api/manage/agent-skills"
        )
        self.assertEqual(
            calls[0][2],
            {
                "agent_code": "agent-1",
                "skill_code": "skill-a",
                "skill_name": "技能A",
            },
        )
        self.assertEqual(calls[1][0], "DELETE")
        self.assertEqual(
            calls[1][1],
            "http://sdk.test/api/manage/agent-skills/agent-1/skill-a",
        )

    def test_tool_bind_payload(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["payload"] = json.loads(request.content)
            return httpx.Response(200, json={"ok": True})

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as http_client:
                service = ToolService(ManageClient(SETTINGS, http_client))
                await service.bind(
                    "agent-1",
                    "mcp-a",
                    "工具A",
                    {"tools": ["search"]},
                )

        asyncio.run(run())

        self.assertEqual(seen["url"], "http://sdk.test/api/manage/agent-tools")
        self.assertEqual(
            seen["payload"],
            {
                "agent_code": "agent-1",
                "tool_code": "mcp-a",
                "tool_name": "工具A",
                "tool_filter": {"tools": ["search"]},
            },
        )


if __name__ == "__main__":
    unittest.main()
