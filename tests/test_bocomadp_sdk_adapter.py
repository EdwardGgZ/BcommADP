"""SDK 适配层最小单元测试。"""

from __future__ import annotations

import asyncio
import json
import unittest

import httpx

from bocomadp_sdk import (
    InvalidAgentIdError,
    ManageClient,
    ManageClientError,
    SdkAdapterSettings,
    from_agent_code,
    normalize_agent_id,
    to_agent_code,
)


class TestAgentIdMapping(unittest.TestCase):
    def test_mapping(self) -> None:
        self.assertEqual(normalize_agent_id(" agent-1 "), "agent-1")
        self.assertEqual(to_agent_code("agent-1"), "agent-1")
        self.assertEqual(from_agent_code("agent-1"), "agent-1")

    def test_invalid(self) -> None:
        with self.assertRaises(InvalidAgentIdError):
            normalize_agent_id("bad id!")


class TestManageClient(unittest.TestCase):
    def test_create_agent_maps_agent_code_and_sends_admin_header(self) -> None:
        seen: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["headers"] = dict(request.headers)
            seen["payload"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "item": {
                        "agent_code": "agent-1",
                        "agent_name": "测试助手",
                    }
                },
            )

        settings = SdkAdapterSettings(
            base_url="http://sdk.test",
            admin_token="secret-token",
        )

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as http_client:
                client = ManageClient(settings, http_client)
                result = await client.create_agent(
                    "agent-1", {"agent_name": "测试助手"}
                )
                self.assertEqual(result["item"]["agent_code"], "agent-1")

        asyncio.run(run())

        self.assertEqual(seen["url"], "http://sdk.test/api/manage/agents")
        self.assertEqual(seen["headers"]["x-admin-token"], "secret-token")
        self.assertEqual(
            seen["payload"],
            {"agent_name": "测试助手", "agent_code": "agent-1"},
        )

    def test_get_profile_uses_agent_code_in_path(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            return httpx.Response(200, json={"agent_code": "agent-1"})

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as http_client:
                client = ManageClient(
                    SdkAdapterSettings(base_url="http://sdk.test"), http_client
                )
                result = await client.get_profile("agent-1")
                self.assertEqual(result["agent_code"], "agent-1")

        asyncio.run(run())

        self.assertEqual(
            seen["url"],
            "http://sdk.test/api/manage/agents/agent-1/profile",
        )

    def test_manage_client_raises_on_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, text="not found")

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as http_client:
                client = ManageClient(
                    SdkAdapterSettings(base_url="http://sdk.test"), http_client
                )
                with self.assertRaises(ManageClientError) as exc_info:
                    await client.get_agent("missing")
                self.assertEqual(exc_info.exception.status_code, 404)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
