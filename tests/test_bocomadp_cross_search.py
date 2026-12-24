"""原平台跨知识搜索链路（配置/引用空间/按 owner 分组检索）适配测试。"""

from __future__ import annotations

import asyncio
import copy
import json
import unittest
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from identity_support import install_test_identity

from bocomadp.products import cross_search, identity as product_identity
from bocomadp.products.enterprise_tools.config.cross_search_config import (
    CrossSearchConfig,
)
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
            "agent-1": {"agent": {"local_tools": []}, "tools": []}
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
                    cross_search,
                    "get_product_repository",
                    return_value=self.repo,
                ),
                patch.object(
                    cross_search, "_agent_service", return_value=self.service
                ),
                patch.object(
                    product_identity,
                    "get_product_repository",
                    return_value=self.repo,
                ),
                patch.object(
                    cross_search,
                    "fetch_space_names",
                    new=AsyncMock(return_value={"SP00000012": "引用空间"}),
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

    def test_config_and_refs_roundtrip_and_bind_tool(self) -> None:
        response = self._call(
            "PUT",
            "/api/agents/agent-1/cross-search-config",
            json_body={
                "user_code": "9501173",
                "search_type": "0",
                "space_code_list": ["SP00000011"],
                "customized_tag_list": ["标签A"],
                "text_top_n": 5,
            },
        )
        self.assertEqual(response.status_code, 200)
        fetched = self._call(
            "GET", "/api/agents/agent-1/cross-search-config"
        )
        self.assertTrue(fetched.json()["configured"])
        self.assertEqual(
            fetched.json()["config"]["space_code_list"], ["SP00000011"]
        )
        self.assertEqual(
            fetched.json()["config"]["customized_tag_list"], ["标签A"]
        )
        self.assertEqual(self.service.updates[0][1], {"local_tools": ["cross_search"]})

        refs = self._call(
            "PUT",
            "/api/agents/agent-1/cross-search-refs",
            json_body=[
                {"owner_user_code": "u2", "space_code": "SP00000012"},
            ],
        )
        self.assertEqual(refs.status_code, 200)
        self.assertEqual(refs.json()["items"][0]["space_name"], "引用空间")
        listed = self._call(
            "GET", "/api/agents/agent-1/cross-search-refs"
        )
        self.assertEqual(
            listed.json()["items"][0]["owner_user_code"], "u2"
        )
        records = asyncio.run(
            self.repo.list("cross_search_refs", filters={"agent_code": "agent-1"})
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["space_code"], "SP00000012")
        self.assertEqual(records[0]["space_name"], "引用空间")

    def test_foreign_user_cannot_update_config(self) -> None:
        denied = self._call(
            "PUT",
            "/api/agents/agent-1/cross-search-config",
            user="bob",
            json_body={"space_code_list": ["SP1"]},
        )
        self.assertEqual(denied.status_code, 403)


class CrossSearchBackendTests(unittest.TestCase):
    def test_groups_by_owner_and_merges_results(self) -> None:
        config = CrossSearchConfig(
            api_url="http://gw/search",
            caller="VD2026000",
            user_code="9501173",
            space_code_list=["SP-GLOBAL"],
            search_type="0",
            text_top_n=5,
            vector_top_n=5,
            rerank_rule_code="RR0005",
            qa_type=[0, 1],
        )
        calls: list[dict[str, Any]] = []

        async def fake_post_gateway(cfg: Any, req_message: str, keyword: str):
            calls.append(json.loads(req_message)["REQ_BODY"]["param"])
            return [{"content": f"hit-{len(calls)}", "score": len(calls)}]

        agent_config = {
            "user_code": "9501173",
            "search_type": "1",
            "space_code_list": ["SP00000011"],
            "customized_tag_list": ["标签A"],
            "text_top_n": 3,
            "vector_top_n": 4,
        }
        refs = [
            {"owner_user_code": "owner2", "space_code": "SP2", "space_name": "引用2"},
            {"owner_user_code": "owner3", "space_code": "SP3", "space_name": "引用3"},
        ]
        with (
            patch.object(
                cross_search, "get_cross_search_config", return_value=config
            ),
            patch.object(
                cross_search,
                "load_agent_config",
                new=AsyncMock(return_value=agent_config),
            ),
            patch.object(
                cross_search, "load_agent_refs", new=AsyncMock(return_value=refs)
            ),
            patch.object(
                cross_search, "_post_gateway", new=fake_post_gateway
            ),
        ):
            raw = asyncio.run(
                cross_search.search_cross_backend(
                    "查询制度", agent_code="agent-1"
                )
            )
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0]["userCode"], "9501173")
        self.assertEqual(calls[0]["spaceCodeList"], ["SP00000011"])
        self.assertEqual(calls[0]["searchType"], "1")
        self.assertEqual(calls[0]["textTopN"], 3)
        self.assertEqual(calls[0]["vectorTopN"], 4)
        self.assertEqual(calls[0]["caller"], "VD2026000")
        self.assertEqual(calls[0]["customizedTagList"], ["标签A"])
        self.assertEqual(calls[0]["qaType"], [0, 1])
        self.assertEqual(calls[1]["userCode"], "owner2")
        self.assertEqual(calls[1]["spaceCodeList"], ["SP2"])
        self.assertEqual(calls[2]["userCode"], "owner3")
        self.assertEqual(calls[2]["spaceCodeList"], ["SP3"])
        merged = json.loads(raw)
        self.assertEqual([item["score"] for item in merged], [3.0, 2.0, 1.0])

    def test_config_without_agent_record_uses_global_defaults(self) -> None:
        config = CrossSearchConfig(
            api_url="http://gw/search",
            caller="VD2026000",
            user_code="9501173",
            space_code_list=["SP-GLOBAL"],
            search_type="0",
            text_top_n=5,
            vector_top_n=5,
        )
        calls: list[dict[str, Any]] = []

        async def fake_post_gateway(cfg: Any, req_message: str, keyword: str):
            calls.append(json.loads(req_message)["REQ_BODY"]["param"])
            return [{"content": "hit", "score": 1}]

        with (
            patch.object(
                cross_search, "get_cross_search_config", return_value=config
            ),
            patch.object(
                cross_search, "load_agent_config", new=AsyncMock(return_value=None)
            ),
            patch.object(
                cross_search, "load_agent_refs", new=AsyncMock(return_value=[])
            ),
            patch.object(
                cross_search, "_post_gateway", new=fake_post_gateway
            ),
        ):
            asyncio.run(
                cross_search.search_cross_backend("关键词", agent_code="agent-2")
            )
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["spaceCodeList"], ["SP-GLOBAL"])
        self.assertEqual(calls[0]["userCode"], "9501173")


if __name__ == "__main__":
    unittest.main()
