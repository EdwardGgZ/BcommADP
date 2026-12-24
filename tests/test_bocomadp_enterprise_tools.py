"""原平台企业工具迁移与本地工具绑定测试。"""

from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx

from bocomadp import ManageClient, SdkAdapterSettings, ToolService
from bocomadp.products.enterprise_tools import registration


class EnterpriseCatalogTests(unittest.TestCase):
    def test_legacy_chinese_tool_names_normalize(self) -> None:
        expected = {
            "通讯录查询": "contact_search",
            "物理系统负责人查询": "physical_contact_search",
            "外数查": "raw_request_tool",
            "汇率查询": "exchange_rate",
            "利率查询": "interest_rate",
            "行内搜索": "vector_search",
            "个人知识库搜索": "personal_search",
            "个人知识库全文检索": "personal_knowledge_request",
            "联网搜索": "online_search",
            "读取工具结果": "read_tool_result",
            "混合搜索": "cross_search",
            "获取当前时间": "get_current_time",
            "回显": "echo",
        }
        for legacy, canonical in expected.items():
            self.assertEqual(registration.normalize_tool_name(legacy), canonical)
        self.assertEqual(registration.normalize_tool_name("custom"), "custom")

    def test_register_enterprise_tools_uses_ascii_names(self) -> None:
        runtime_tools = MagicMock()
        runtime_tools.register = AsyncMock()
        registered = asyncio.run(
            registration.register_enterprise_tools(runtime_tools)
        )
        names = [call.args[0] for call in runtime_tools.register.await_args_list]
        self.assertEqual(names, registered)
        self.assertIn("contact_search", names)
        self.assertIn("exchange_rate", names)
        self.assertIn("personal_knowledge_request", names)
        self.assertIn("get_current_time", names)
        self.assertTrue(all(str(name).isascii() for name in names))


class LocalToolBindingTests(unittest.TestCase):
    def test_bind_local_tool_updates_agent_local_tools(self) -> None:
        calls: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content) if request.content else None
            url = str(request.url)
            calls.append({"method": request.method, "url": url, "body": body})
            if url.endswith("/api/manage/local-tools"):
                return httpx.Response(
                    200,
                    json={"items": [{"toolCode": "contact_search"}]},
                )
            if url.endswith("/api/manage/agents/agent-1/profile"):
                return httpx.Response(
                    200,
                    json={
                        "agent": {"agentCode": "agent-1", "localTools": []},
                        "skills": [],
                        "tools": [],
                    },
                )
            if url.endswith("/api/manage/agents/agent-1"):
                if request.method == "GET":
                    return httpx.Response(
                        200,
                        json={"item": {"agentCode": "agent-1", "localTools": []}},
                    )
                return httpx.Response(200, json={"item": {"agentCode": "agent-1"}})
            return httpx.Response(404, json={"detail": "not found"})

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as http_client:
                service = ToolService(
                    ManageClient(
                        SdkAdapterSettings(base_url="http://sdk.test"),
                        http_client,
                    )
                )
                await service.bind("agent-1", "通讯录查询")

        asyncio.run(run())
        update = [
            call for call in calls
            if call["method"] == "PUT"
            and call["url"].endswith("/api/manage/agents/agent-1")
        ]
        self.assertEqual(len(update), 1)
        self.assertEqual(update[0]["body"]["local_tools"], ["contact_search"])


class LegacySettingsMigrationTests(unittest.TestCase):
    def test_split_whitelist_names_maps_chinese_and_mcp(self) -> None:
        from bocomadp.products.legacy_migration import split_whitelist_names

        local, mcp = split_whitelist_names(
            ["通讯录查询", "汇率查询", "读取工具结果", "browser-use", "browser-use"],
            {"contact_search", "exchange_rate", "read_tool_result"},
        )
        self.assertEqual(local, ["contact_search", "exchange_rate", "read_tool_result"])
        self.assertEqual(mcp, ["browser-use"])

    def test_parse_legacy_cross_search_config_parses_json_lists(self) -> None:
        from bocomadp.products.legacy_migration import (
            parse_legacy_cross_search_config,
        )

        config = parse_legacy_cross_search_config(
            {
                "user_code": "9501173",
                "search_type": "0",
                "space_code_list": '["SP00000011"]',
                "team_space_code_list": "[]",
                "psnl_space_code_id": "",
                "psnl_category_id_list": "[]",
                "customized_tag_list": '["标签A"]',
                "text_top_n": 5,
                "vector_top_n": None,
            }
        )
        self.assertEqual(
            config,
            {
                "user_code": "9501173",
                "search_type": "0",
                "space_code_list": ["SP00000011"],
                "team_space_code_list": [],
                "psnl_space_code_id": "",
                "psnl_category_id_list": [],
                "customized_tag_list": ["标签A"],
                "text_top_n": 5,
                "vector_top_n": None,
            },
        )

    def test_skill_catalog_entries_and_codes_cover_custom_skills(self) -> None:
        import tempfile
        from pathlib import Path

        from bocomadp.products.legacy_migration import (
            build_skill_catalog,
            load_agent_skill_entries,
            resolve_skill_catalog_entry,
            skill_code_from_name,
            split_skill_reference,
        )

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "我的报表技能"
            (folder / "scripts").mkdir(parents=True)
            (folder / "SKILL.md").write_text(
                "---\nname: 我的报表技能\ndescription: 生成报表\n---\n# 报表\n",
                encoding="utf-8",
            )
            (folder / "scripts" / "run.py").write_text("print('ok')\n", encoding="utf-8")
            catalog = build_skill_catalog(
                tmp,
                [
                    {
                        "name": "snapshot-skill",
                        "payload": '{"display_name":"快照技能","description":"旧库","markdown":"# 旧库"}',
                    }
                ],
            )
            local = resolve_skill_catalog_entry(catalog, "bocom:我的报表技能")
            self.assertIsNotNone(local)
            self.assertEqual(local["name"], "我的报表技能")
            self.assertEqual(local["description"], "生成报表")
            self.assertEqual(sorted(local["files"]), ["scripts/run.py"])
            snapshot = resolve_skill_catalog_entry(catalog, "snapshot-skill")
            self.assertEqual(snapshot["name"], "快照技能")
            self.assertEqual(snapshot["markdown"], "# 旧库")

        entries = load_agent_skill_entries(
            [
                {
                    "agent_id": "legacy-agent",
                    "payload": {
                        "skills": [
                            {"type": "skillhub", "name": "bocom:我的报表技能"},
                            {"type": "skillhub", "name": "bocom:我的报表技能"},
                            {"type": "uploaded", "name": "本地技能"},
                        ]
                    },
                }
            ]
        )
        self.assertEqual(
            entries["legacy-agent"],
            [
                {"type": "skillhub", "name": "bocom:我的报表技能"},
                {"type": "uploaded", "name": "本地技能"},
            ],
        )
        self.assertEqual(split_skill_reference("bocom:excel智能分析"), "excel智能分析")
        self.assertEqual(skill_code_from_name("bocom:excel智能分析"), "excel智能分析")
        self.assertEqual(skill_code_from_name("a/b c"), "a-b-c")
        self.assertTrue(skill_code_from_name("!!!").startswith("legacy-"))
