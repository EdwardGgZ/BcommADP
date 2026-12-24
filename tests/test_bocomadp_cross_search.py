"""智能体级知识库选库配置测试（平台写 SDK config.knowledge 块）。"""

from __future__ import annotations

import asyncio
import copy
import unittest
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from identity_support import install_test_identity

from bocomadp.adapters.bocomagent import get_agent_config_policy
from bocomadp.products import cross_search, identity as product_identity
from bocomadp.products.store import InMemoryProductRepository


class _FakeAgentService:
    def __init__(self) -> None:
        self.agents: dict[str, dict[str, Any]] = {
            "agent-1": {
                "agent_code": "agent-1",
                "name": "知识助手",
                "created_by": "alice",
            }
        }
        self.profiles: dict[str, dict[str, Any]] = {
            "agent-1": {"agent": {"local_tools": []}, "config": {}}
        }
        self.updates: list[tuple[str, dict[str, Any]]] = []

    async def get_agent(self, agent_code: str) -> dict[str, Any]:
        if agent_code not in self.agents:
            raise RuntimeError(f"agent not found: {agent_code}")
        return copy.deepcopy(self.agents[agent_code])

    async def get_profile(self, agent_code: str) -> dict[str, Any]:
        return copy.deepcopy(self.profiles[agent_code])

    async def update_agent(
        self, agent_code: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self.updates.append((agent_code, dict(payload)))
        self.profiles[agent_code]["agent"].update(payload)
        return copy.deepcopy(self.agents[agent_code])

    async def update_profile(
        self, agent_code: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self.updates.append((agent_code, dict(payload)))
        cfg = dict(self.profiles[agent_code].get("config") or {})
        cfg.update(payload.get("config") or {})
        self.profiles[agent_code]["config"] = cfg
        return copy.deepcopy(self.agents[agent_code])


class CrossSearchConfigRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = InMemoryProductRepository()
        self.service = _FakeAgentService()

    def _call(
        self,
        method: str,
        path: str,
        *,
        user: str = "alice",
        json_body: Any = None,
    ) -> httpx.Response:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(cross_search.router)

        async def run() -> httpx.Response:
            with (
                patch.object(
                    cross_search, "_agent_service", return_value=self.service
                ),
                patch.object(
                    product_identity,
                    "get_product_repository",
                    return_value=self.repo,
                ),
                patch(
                    "bocomadp.versions.service.record_agent_version",
                    new=AsyncMock(return_value=None),
                ),
            ):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://test",
                ) as client:
                    return await client.request(
                        method,
                        path,
                        headers={"X-User-ID": user},
                        json=json_body,
                    )

        return asyncio.run(run())

    def test_unconfigured_returns_false(self) -> None:
        response = self._call("GET", "/api/agents/agent-1/cross-search-config")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["configured"])
        self.assertIsNone(response.json()["config"])

    def test_config_roundtrip_writes_sdk_knowledge_block(self) -> None:
        body = {
            "enabled": True,
            "user_code": "9501173",
            "search_type": "0",
            "space_codes": ["SP00000011"],
            "text_top_n": 5,
        }
        response = self._call(
            "PUT", "/api/agents/agent-1/cross-search-config", json_body=body
        )
        self.assertEqual(response.status_code, 200)
        fetched = self._call("GET", "/api/agents/agent-1/cross-search-config")
        self.assertTrue(fetched.json()["configured"])
        self.assertEqual(
            fetched.json()["config"]["space_codes"], ["SP00000011"]
        )
        self.assertEqual(fetched.json()["config"]["text_top_n"], 5)
        # 写入的是 SDK config.knowledge 块，不绑定平台 local_tools
        saved_profile = self.service.updates[0][1]
        self.assertIn("config", saved_profile)
        self.assertEqual(
            saved_profile["config"]["knowledge"]["space_codes"], ["SP00000011"]
        )
        self.assertEqual(self.service.updates[0][0], "agent-1")

    def test_reset_disables_knowledge_without_removing_profile(self) -> None:
        self._call(
            "PUT",
            "/api/agents/agent-1/cross-search-config",
            json_body={"space_codes": ["SP00000011"]},
        )
        response = self._call(
            "DELETE", "/api/agents/agent-1/cross-search-config"
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["configured"])
        fetched = self._call("GET", "/api/agents/agent-1/cross-search-config")
        self.assertFalse(fetched.json()["configured"])

    def test_rejects_non_sdk_fields(self) -> None:
        response = self._call(
            "PUT",
            "/api/agents/agent-1/cross-search-config",
            json_body={"space_code_list": ["SP00000011"]},
        )
        self.assertEqual(response.status_code, 422)

    def test_rejects_invalid_search_type_and_coerces_space_codes(self) -> None:
        bad_type = self._call(
            "PUT",
            "/api/agents/agent-1/cross-search-config",
            json_body={"search_type": "9"},
        )
        self.assertEqual(bad_type.status_code, 422)
        coerced = self._call(
            "PUT",
            "/api/agents/agent-1/cross-search-config",
            json_body={"space_codes": "SP00000011"},
        )
        self.assertEqual(coerced.status_code, 200)
        self.assertEqual(
            coerced.json()["config"]["space_codes"], ["SP00000011"]
        )

    def test_foreign_user_cannot_update_config(self) -> None:
        denied = self._call(
            "PUT",
            "/api/agents/agent-1/cross-search-config",
            user="bob",
            json_body={"space_codes": ["SP1"]},
        )
        self.assertEqual(denied.status_code, 403)


class SdkKnowledgePolicyValidationTests(unittest.TestCase):
    def test_valid_knowledge_block_matches_sdk_model(self) -> None:
        block = get_agent_config_policy().validate(
            {
                "knowledge": {
                    "enabled": True,
                    "space_codes": ["SP00000011", "SP00000012"],
                    "user_code": "9501173",
                    "search_type": "0",
                    "text_top_n": 5,
                }
            }
        )
        self.assertEqual(
            block["knowledge"]["space_codes"], ["SP00000011", "SP00000012"]
        )
        self.assertTrue(block["knowledge"]["enabled"])

    def test_unknown_field_rejected(self) -> None:
        with self.assertRaises(ValueError):
            get_agent_config_policy().validate(
                {"knowledge": {"enabled": True, "team_space_code_list": ["SP1"]}}
            )


if __name__ == "__main__":
    unittest.main()
