"""配置块边界测试：SDK 五块模型是配置结构的唯一真源。"""

from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

import httpx

from bocomadp import AgentService, ManageClient, SdkAdapterSettings
from bocomadp.adapters.bocomagent import get_agent_config_policy

SETTINGS = SdkAdapterSettings(base_url="http://sdk.test")


class TestConfigPolicy(unittest.TestCase):
    def test_accepts_sdk_blocks_and_normalizes(self) -> None:
        config = get_agent_config_policy().validate(
            {
                "memory": {
                    "injection_enabled": True,
                    "extraction_enabled": False,
                },
                "context": {"trigger_ratio": 0.8, "reserve_ratio": 0.1},
                "knowledge": {"enabled": True, "search_type": "0"},
                "workspace": {"enabled": True, "backend": "local"},
            },
            agent_code="agent-1",
        )
        self.assertEqual(config["memory"]["update_rounds"], 10)
        self.assertEqual(config["context"]["trigger_ratio"], 0.8)
        self.assertEqual(config["knowledge"]["enabled"], True)
        self.assertEqual(config["workspace"]["isolation"], "session")

    def test_rejects_unknown_block_and_field(self) -> None:
        with self.assertRaises(ValueError):
            get_agent_config_policy().validate(
                {"react_config": {"max_iters": 5}}, agent_code="agent-1"
            )
        with self.assertRaises(ValueError):
            get_agent_config_policy().validate(
                {"memory": {"injection_enabled": True, "typo": 1}},
                agent_code="agent-1",
            )
        with self.assertRaises(ValueError):
            get_agent_config_policy().validate(
                {"telemetry": {"content_enabled": True, "typo": 1}},
                agent_code="agent-1",
            )

    def test_runtime_app_env_raises_native_agent_concurrency_default(self) -> None:
        from micro_config import APP_CONFIG

        self.assertGreaterEqual(APP_CONFIG.DEFAULT_MAX_RUNNING, 1000)

    def test_memory_and_telemetry_support_boolean_shorthand(self) -> None:
        disabled = get_agent_config_policy().validate(
            {"memory": False, "telemetry": True}, agent_code="agent-1"
        )
        self.assertFalse(disabled["memory"]["injection_enabled"])
        self.assertFalse(disabled["memory"]["extraction_enabled"])
        self.assertTrue(disabled["telemetry"]["content_enabled"])

        enabled = get_agent_config_policy().validate(
            {"memory": True, "telemetry": {"content_enabled": False}},
            agent_code="agent-1",
        )
        self.assertTrue(enabled["memory"]["injection_enabled"])
        self.assertTrue(enabled["memory"]["extraction_enabled"])
        self.assertFalse(enabled["telemetry"]["content_enabled"])


class TestAgentServiceBoundary(unittest.TestCase):
    def test_to_sdk_rejects_unknown_fields_and_bad_config(self) -> None:
        service = AgentService(ManageClient(SETTINGS))
        self.assertEqual(
            service.to_sdk({"name": "助手", "scene_code": "P2024146"}),
            {"agent_name": "助手", "scene_code": "P2024146"},
        )
        with self.assertRaisesRegex(ValueError, "SDK 不支持"):
            service.to_sdk({"react_config": {}})
        with self.assertRaisesRegex(ValueError, "不受 SDK 支持"):
            service.to_sdk({"config_json": {"context_config": {}}})

    def test_update_profile_maps_bindings_and_config(self) -> None:
        calls: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={
                    "agentCode": "agent-1",
                    "config": {"memory": None},
                    "skills": [{"skillCode": "skill-a"}],
                    "tools": [],
                },
            )

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as client:
                service = AgentService(ManageClient(SETTINGS, client))
                result = await service.update_profile(
                    "agent-1",
                    {
                        "config": {
                            "memory": {
                                "injection_enabled": True,
                                "extraction_enabled": False,
                            }
                        },
                        "skills": [{"skill_code": "skill-a"}],
                        "tools": [
                            {"tool_code": "mcp-a", "tool_filter": {"tools": ["x"]}}
                        ],
                    },
                )
                self.assertEqual(result["agent_code"], "agent-1")
                self.assertEqual(result["skills"][0]["skill_code"], "skill-a")

        asyncio.run(run())

        self.assertEqual(
            calls,
            [
                {
                    "code1": "agent-1",
                    "config": {
                        "memory": {
                            "injection_enabled": True,
                            "extraction_enabled": False,
                            "update_rounds": 10,
                            "memory_prompt": "",
                            "top_k": 5,
                        }
                    },
                    "skills": ["skill-a"],
                    "tools": [
                        {"tool_code": "mcp-a", "tool_filter": {"tools": ["x"]}}
                    ],
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()
