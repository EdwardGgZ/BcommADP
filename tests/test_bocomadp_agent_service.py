"""平台 Agent 服务层单元测试。"""

from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

import httpx

from bocomadp import (
    AgentService,
    ManageClient,
    SdkAdapterSettings,
)


SETTINGS = SdkAdapterSettings(base_url="http://sdk.test")


class TestAgentService(unittest.TestCase):
    def test_create_maps_platform_fields(self) -> None:
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["payload"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "resource": "agents",
                    "item": {
                        "agent_code": "agent-1",
                        "agent_name": "测试助手",
                        "description": "描述",
                        "system_prompt": "提示词",
                    },
                },
            )

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as http_client:
                service = AgentService(ManageClient(SETTINGS, http_client))
                result = await service.create_agent(
                    "agent-1",
                    {
                        "name": "测试助手",
                        "description": "描述",
                        "system_prompt": "提示词",
                    },
                )
                self.assertEqual(result["agent_id"], "agent-1")
                self.assertEqual(result["name"], "测试助手")
                self.assertEqual(result["description"], "描述")

        asyncio.run(run())

        self.assertEqual(
            seen["payload"],
            {
                "agent_name": "测试助手",
                "description": "描述",
                "system_prompt": "提示词",
                "agent_code": "agent-1",
            },
        )

    def test_list_maps_items_and_total(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "resource": "agents",
                    "total": 2,
                    "items": [
                        {"agent_code": "a-1", "agent_name": "助手一"},
                        {"agent_code": "a-2", "agent_name": "助手二"},
                    ],
                },
            )

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as http_client:
                service = AgentService(ManageClient(SETTINGS, http_client))
                result = await service.list_agents()
                self.assertEqual(result["total"], 2)
                self.assertEqual(result["items"][0]["agent_id"], "a-1")
                self.assertEqual(result["items"][1]["name"], "助手二")

        asyncio.run(run())

    def test_copy_creates_new_agent_from_source(self) -> None:
        calls: list[tuple[str, dict[str, Any] | None]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "GET":
                calls.append(("get", None))
                return httpx.Response(
                    200,
                    json={
                        "agent_code": "source",
                        "agent_name": "原助手",
                        "description": "原描述",
                        "system_prompt": "原提示词",
                    },
                )

            payload = json.loads(request.content)
            calls.append(("post", payload))
            return httpx.Response(
                200,
                json={
                    "resource": "agents",
                    "item": {
                        "agent_code": "copied",
                        "agent_name": payload["agent_name"],
                        "description": payload.get("description", ""),
                        "system_prompt": payload.get("system_prompt", ""),
                    },
                },
            )

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as http_client:
                service = AgentService(ManageClient(SETTINGS, http_client))
                result = await service.copy_agent(
                    "source",
                    "copied",
                    {"name": "复制助手"},
                )
                self.assertEqual(result["agent_id"], "copied")
                self.assertEqual(result["name"], "复制助手")
                self.assertEqual(result["description"], "原描述")

        asyncio.run(run())

        self.assertEqual(calls[0][0], "get")
        self.assertEqual(calls[1][0], "post")
        self.assertEqual(calls[1][1]["agent_code"], "copied")
        self.assertEqual(calls[1][1]["agent_name"], "复制助手")


if __name__ == "__main__":
    unittest.main()
