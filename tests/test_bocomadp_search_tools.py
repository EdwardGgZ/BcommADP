"""检索服务、联网检索工具与深度研究技能单元测试。"""

from __future__ import annotations

import asyncio
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx

from bocomadp.ids import AGENT_CREATOR_CODE
from bocomadp.products import agent_tools, knowledge
from bocomadp.services import search_service
from bocomadp.services.search_service import SearchService

ROOT = Path(__file__).resolve().parents[1]


class _FakeRuntimeConfig:
    def __init__(
        self,
        *,
        faq_url: str = "http://faq.local/searchKnowledgeStandard.do",
        knowledge_url: str = "http://kb.local/searchKnowledgeStandard.do",
    ) -> None:
        self._faq_url = faq_url
        self._knowledge_url = knowledge_url

    def faq_api_base_url(self) -> str:
        return self._faq_url

    def faq_params(self) -> dict:
        return {
            "spaceCodeList": ["SP0000001"],
            "caller": "TEST_FAQ",
            "vectorMinScore": 0.5,
        }

    def faq_timeout(self) -> float:
        return 3.0

    def knowledge_api_base_url(self) -> str:
        return self._knowledge_url

    def knowledge_params(self) -> dict:
        return {
            "spaceCodeList": ["SP0000001"],
            "caller": "TEST_FAQ",
            "searchType": "0",
        }

    def knowledge_timeout(self) -> float:
        return 4.0


def _knowledge_payload() -> dict:
    return {
        "RSP_HEAD": {"TRAN_SUCCESS": "1", "TRAN_MSG": "success"},
        "RSP_BODY": {
            "result": {
                "rerankResultList": [
                    {
                        "paraId": "faq-002",
                        "content": "手机银行首页→我的账户即可查看实时余额",
                        "score": 0.92,
                        "paraTitle": "如何查询银行卡余额",
                        "qaType": "FAQ",
                        "fileId": "doc-001",
                        "fileName": "账户服务FAQ手册.pdf",
                    }
                ],
                "vectorGroupList": [
                    {
                        "paraId": "qp-001",
                        "content": "结构性存款是嵌入金融衍生产品的存款",
                        "score": 0.7,
                        "paraTitle": "什么是结构性存款",
                        "qaType": "QP",
                        "fileId": "doc-003",
                        "fileName": "产品知识库.pdf",
                    },
                    {
                        "paraId": "faq-002",
                        "content": "手机银行首页→我的账户即可查看实时余额",
                        "score": 0.92,
                        "paraTitle": "如何查询银行卡余额",
                        "qaType": "FAQ",
                        "fileId": "doc-001",
                        "fileName": "账户服务FAQ手册.pdf",
                    },
                ],
            }
        },
    }


class SearchServiceTests(unittest.TestCase):
    def _service(self, handler) -> SearchService:
        return SearchService(
            _FakeRuntimeConfig(),
            transport=httpx.MockTransport(handler),
        )

    def test_knowledge_search_sends_req_message_and_normalizes_hits(self) -> None:
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["form"] = parse_qs(request.content.decode())
            return httpx.Response(200, json=_knowledge_payload())

        result = asyncio.run(
            self._service(handler).search_knowledge("如何查询银行卡余额", user_code="u1")
        )
        self.assertTrue(result["available"])
        self.assertEqual(captured["url"], "http://kb.local/searchKnowledgeStandard.do")
        message = json.loads(captured["form"]["REQ_MESSAGE"][0])
        param = message["REQ_BODY"]["param"]
        self.assertEqual(param["keyword"], "如何查询银行卡余额")
        self.assertEqual(param["userCode"], "u1")
        self.assertEqual(param["spaceCodeList"], ["SP0000001"])
        self.assertEqual(result["total"], 2)
        first = result["results"][0]
        self.assertEqual(first["content"], "手机银行首页→我的账户即可查看实时余额")
        self.assertEqual(first["title"], "如何查询银行卡余额")
        self.assertEqual(first["source"], "账户服务FAQ手册.pdf")
        self.assertEqual(first["document_id"], "doc-001")
        self.assertEqual(first["chunk_id"], "faq-002")
        self.assertEqual(first["score"], 0.92)
        self.assertEqual(result["results"][1]["qa_type"], "QP")

    def test_faq_search_forces_faq_only(self) -> None:
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["form"] = parse_qs(request.content.decode())
            return httpx.Response(200, json=_knowledge_payload())

        result = asyncio.run(self._service(handler).search_faq("如何查询余额"))
        param = json.loads(captured["form"]["REQ_MESSAGE"][0])["REQ_BODY"]["param"]
        self.assertEqual(param["qaType"], [0])
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["qa_type"], "FAQ")

    def test_knowledge_search_unavailable_on_http_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="boom")

        result = asyncio.run(self._service(handler).search_knowledge("测试"))
        self.assertFalse(result["available"])
        self.assertIn("不可用", result["message"])
        self.assertEqual(result["results"], [])

    def test_knowledge_search_unavailable_when_url_missing(self) -> None:
        service = SearchService(
            _FakeRuntimeConfig(faq_url="", knowledge_url=""),
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={})
            ),
        )
        result = asyncio.run(service.search_knowledge("测试"))
        self.assertFalse(result["available"])
        self.assertIn("未配置", result["message"])

    def test_faq_search_unavailable_on_bad_payload(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"RSP_HEAD": {"TRAN_SUCCESS": "0", "TRAN_MSG": "参数缺失"}})

        result = asyncio.run(self._service(handler).search_faq("测试"))
        self.assertFalse(result["available"])
        self.assertIn("参数缺失", result["message"])

    def test_online_search_unconfigured_returns_unavailable(self) -> None:
        service = SearchService(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"results": []})
        ))
        with patch.dict(os.environ, {"ONLINE_SEARCH_API_BASE_URL": ""}):
            result = asyncio.run(service.search_online("测试"))
        self.assertFalse(result["available"])
        self.assertIn("ONLINE_SEARCH_API_BASE_URL", result["message"])
        self.assertEqual(result["results"], [])

    def test_online_search_configured_returns_title_url_snippet(self) -> None:
        captured: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["body"] = json.loads(request.content.decode())
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "示例标题",
                            "url": "https://example.com/a",
                            "snippet": "示例摘要",
                        }
                    ]
                },
            )

        service = SearchService(transport=httpx.MockTransport(handler))
        env = {
            "ONLINE_SEARCH_API_BASE_URL": "http://search.local/api",
            "ONLINE_SEARCH_API_TIMEOUT": "5",
        }
        with patch.dict(os.environ, env):
            result = asyncio.run(service.search_online("测试主题", top_k=3))
        self.assertTrue(result["available"])
        self.assertEqual(captured["url"], "http://search.local/api")
        self.assertEqual(captured["body"], {"query": "测试主题", "top_k": 3})
        self.assertEqual(
            result["results"],
            [
                {
                    "title": "示例标题",
                    "url": "https://example.com/a",
                    "snippet": "示例摘要",
                }
            ],
        )


class SearchToolAndRouteTests(unittest.TestCase):
    def test_runtime_tools_bind_search_tools_to_creator(self) -> None:
        bindings: list[tuple[str, list[str] | None]] = []

        class _RuntimeTools:
            async def register(
                self, name, func, *, description, json_schema, agent_codes=None
            ) -> None:
                bindings.append((name, agent_codes))

        with patch.object(
            agent_tools, "get_runtime_tools", return_value=_RuntimeTools()
        ):
            asyncio.run(agent_tools.register_platform_tools())

        self.assertIn(
            (agent_tools.TOOL_NAME, [AGENT_CREATOR_CODE]), bindings
        )
        self.assertIn(
            (agent_tools.ONLINE_SEARCH_TOOL_NAME, [AGENT_CREATOR_CODE]), bindings
        )

    def test_online_search_tool_delegates_to_service(self) -> None:
        class _FakeService:
            async def search_online(self, query, *, top_k=5):
                return {
                    "available": True,
                    "message": "",
                    "query": query,
                    "results": [{"title": "T", "url": "U", "snippet": "S"}],
                    "total": 1,
                }

        with patch.object(
            agent_tools, "_search_service", return_value=_FakeService()
        ):
            result = asyncio.run(agent_tools.online_search("query", top_k=2))
        self.assertEqual(result["total"], 1)

    def test_kb_route_delegates_to_search_service(self) -> None:
        class _Repo:
            async def get(self, domain, record_id):
                return {"id": record_id, "name": "kb", "user_id": "alice"}

        class _FakeService:
            async def search_knowledge(self, query, *, user_code=""):
                return {
                    "available": True,
                    "message": "",
                    "query": query,
                    "results": [],
                    "total": 0,
                    "user_code": user_code,
                }

        request = SimpleNamespace(
            state=SimpleNamespace(user=SimpleNamespace(user_id="alice"))
        )
        with patch.object(knowledge, "get_product_repository", return_value=_Repo()), patch.object(
            knowledge, "get_knowledge_port", return_value=_FakeService()
        ):
            result = asyncio.run(
                knowledge.search_kb("kb-1", {"query": "余额"}, request)
            )
        self.assertTrue(result["available"])
        self.assertEqual(result["user_code"], "alice")


class DeepResearchCapabilityTests(unittest.TestCase):
    def test_deep_research_runs_in_workbench_prompt_and_public_skills(self) -> None:
        from bocomadp.products import builtin_agents

        prompt = builtin_agents.SYSTEM_PROMPT
        self.assertIn("platform_knowledge_search", prompt)
        self.assertIn("platform_online_search", prompt)
        self.assertIn("outputs", prompt)
        # 不再伪造无原平台资产的内置技能，只保留仓库已有公共技能
        for code in ("doc-processing", "data-analysis", "deep-research"):
            self.assertFalse(
                (ROOT / "runtime/agent_configs/skills" / code).exists()
            )
            self.assertNotIn(code, builtin_agents.DEFAULT_SKILL_CODES)
        registry = (ROOT / "runtime/agent_configs/skills.yml").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("name: deep-research", registry)


if __name__ == "__main__":
    unittest.main()
