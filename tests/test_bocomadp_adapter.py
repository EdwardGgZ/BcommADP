"""SDK 适配层最小单元测试。"""

from __future__ import annotations

import asyncio
import json
import os
import unittest
from unittest.mock import patch

import httpx

from bocomadp import (
    InvalidAgentCodeError,
    ManageClient,
    ManageClientError,
    PlatformSettings,
    SdkAdapterSettings,
    from_agent_code,
    normalize_agent_code,
    to_agent_code,
)


class TestAgentCodeMapping(unittest.TestCase):
    def test_mapping(self) -> None:
        self.assertEqual(normalize_agent_code(" agent-1 "), "agent-1")
        self.assertEqual(to_agent_code("agent-1"), "agent-1")
        self.assertEqual(from_agent_code("agent-1"), "agent-1")

    def test_invalid(self) -> None:
        with self.assertRaises(InvalidAgentCodeError):
            normalize_agent_code("bad id!")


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


class TestPlatformSettings(unittest.TestCase):
    def test_dsn_reads_platform_prefixed_env(self) -> None:
        env = {
            "BOCOMADP_DB_HOST": "db.internal",
            "BOCOMADP_DB_PORT": "3307",
            "BOCOMADP_DB_DATABASE": "adp",
            "BOCOMADP_DB_USER": "adp_user",
            "BOCOMADP_DB_PASSWORD": "p@ss",
        }
        with patch.dict(os.environ, env, clear=False):
            settings = PlatformSettings.from_env()

        self.assertEqual(
            settings.dsn(),
            "mysql+aiomysql://adp_user:p%40ss@db.internal:3307/adp"
            "?charset=utf8mb4",
        )

    def test_dsn_ignores_sdk_storage_vars(self) -> None:
        env = {
            "OB_MYSQL_HOST": "sdk-host",
            "OB_MYSQL_PORT": "9999",
            "OB_MYSQL_DATABASE": "sdk_db",
            "OB_MYSQL_USER": "sdk_user",
            "OB_MYSQL_PASSWORD": "sdk_pass",
            "BOCOMADP_DB_HOST": "adp-host",
            "BOCOMADP_DB_PORT": "3306",
            "BOCOMADP_DB_DATABASE": "adp_db",
            "BOCOMADP_DB_USER": "adp_user",
            "BOCOMADP_DB_PASSWORD": "adp_pass",
        }
        with patch.dict(os.environ, env, clear=False):
            settings = PlatformSettings.from_env()

        self.assertEqual(
            settings.dsn(),
            "mysql+aiomysql://adp_user:adp_pass@adp-host:3306/adp_db"
            "?charset=utf8mb4",
        )

    def test_validate_rejects_local_workspace_in_any_env(self) -> None:
        for env_name in ("sit", "prd"):
            with self.subTest(env=env_name):
                env = {
                    "ENV": env_name,
                    "WORKSPACE_BACKEND": "local",
                    "ONLINE_SEARCH_API_BASE_URL": "http://search.local",
                }
                with patch.dict(os.environ, env, clear=False):
                    with self.assertRaises(ValueError):
                        PlatformSettings.from_env().validate()

    def test_validate_warns_missing_online_search_with_sandbox(self) -> None:
        env = {
            "ENV": "sit",
            "WORKSPACE_BACKEND": "k8s",
            "ADP_K8S_KUBECONFIG": "/tmp/kubeconfig",
            "ONLINE_SEARCH_API_BASE_URL": "",
        }
        with patch.dict(os.environ, env, clear=False):
            warnings = PlatformSettings.from_env().validate()

        self.assertTrue(any("ONLINE_SEARCH_API_BASE_URL" in item for item in warnings))

    def test_validate_accepts_isolated_workspace_and_online_search(self) -> None:
        env = {
            "ENV": "prd",
            "WORKSPACE_BACKEND": "opentrek_http",
            "ONLINE_SEARCH_API_BASE_URL": "http://search.local",
        }
        with patch.dict(os.environ, env, clear=False):
            warnings = PlatformSettings.from_env().validate()

        self.assertEqual(warnings, [])


if __name__ == "__main__":
    unittest.main()
