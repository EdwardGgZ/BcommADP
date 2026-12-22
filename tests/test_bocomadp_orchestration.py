"""平台编排服务与一句话创建工厂测试。"""

from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any
from unittest.mock import patch

from bocomadp.ids import AGENT_CREATOR_CODE
from bocomadp.products import agent_factory, agent_tools
from bocomadp.products.orchestration import (
    EXECUTABLE_PATTERNS,
    OrchestrationError,
    OrchestrationService,
)
from bocomadp.products.store import InMemoryProductRepository
from bocomadp.sdk.manage_client import ManageClientError
from bocomadp.services.skill_service import SkillService


class _FakeManageClient:
    def __init__(self) -> None:
        self.intents: dict[str, dict[str, Any]] = {}
        self.mappings: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, str, Any]] = []
        self.fail_mapping_create = False

    async def list_resources(
        self, resource: str, *, limit: int = 200, offset: int = 0
    ) -> dict[str, Any]:
        if resource == "intents":
            items = [dict(v) for v in self.intents.values()]
        elif resource == "intent-skill-mappings":
            items = [dict(v) for v in self.mappings.values()]
        else:
            raise AssertionError(resource)
        return {"items": items, "total": len(items)}

    async def create_resource(
        self, resource: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self.calls.append(("create", resource, dict(payload)))
        if resource == "intents":
            key = payload["intent_type"]
            if key in self.intents:
                raise ManageClientError(409, "意图已存在")
            self.intents[key] = {
                "intentType": key,
                "intentName": payload.get("intent_name", ""),
                "category": payload.get("category", ""),
                "description": payload.get("description", ""),
                "parentCode": payload.get("parent_code"),
                "level": payload.get("level", 1),
                "typicalQuestions": payload.get("typical_questions", []),
                "patternType": payload.get("pattern_type"),
                "subAgentNames": payload.get("sub_agent_names", []),
                "maxRounds": payload.get("max_rounds"),
                "status": payload.get("status", 1),
                "sortOrder": payload.get("sort_order", 0),
            }
            return {"item": self.intents[key]}
        if resource == "intent-skill-mappings":
            if self.fail_mapping_create:
                raise ManageClientError(400, "mapping_invalid")
            key = payload["intent_type"]
            self.mappings[key] = {
                "intentType": key,
                "agent": payload.get("agent"),
                "skills": payload.get("skills", []),
                "strategyPriority": payload.get("strategy_priority", {}),
            }
            return {"item": self.mappings[key]}
        raise AssertionError(resource)

    async def update_resource(
        self, resource: str, code: str, *, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self.calls.append(("update", resource, dict(payload)))
        if resource == "intents":
            item = self.intents[code]
            item.update({
                "intentName": payload.get("intent_name", item.get("intentName")),
                "category": payload.get("category", item.get("category")),
                "description": payload.get("description", item.get("description")),
                "parentCode": payload.get("parent_code"),
                "level": payload.get("level", item.get("level")),
                "typicalQuestions": payload.get(
                    "typical_questions", item.get("typicalQuestions")
                ),
                "patternType": payload.get("pattern_type", item.get("patternType")),
                "subAgentNames": payload.get(
                    "sub_agent_names", item.get("subAgentNames")
                ),
                "maxRounds": payload.get("max_rounds", item.get("maxRounds")),
                "status": payload.get("status", item.get("status")),
                "sortOrder": payload.get("sort_order", item.get("sortOrder")),
            })
            if "agent" in payload:
                mapping = self.mappings.setdefault(
                    code,
                    {
                        "intentType": code,
                        "skills": [],
                        "strategyPriority": {},
                    },
                )
                mapping["agent"] = payload["agent"]
            return {"item": item}
        raise AssertionError(resource)

    async def delete_resource(self, resource: str, code: str) -> None:
        self.calls.append(("delete", resource, code))
        if resource == "intents":
            if code not in self.intents:
                raise ManageClientError(404, "意图不存在")
            self.intents.pop(code, None)
            self.mappings.pop(code, None)
        else:
            raise AssertionError(resource)


class _FakeAgentService:
    def __init__(self) -> None:
        self.agents: dict[str, dict[str, Any]] = {}
        self.profiles: dict[str, dict[str, Any]] = {}
        self.deleted: list[str] = []
        self.created: list[tuple[str, dict[str, Any]]] = []
        self.profile_updates: list[tuple[str, dict[str, Any]]] = []
        self.fail_create_code: str | None = None
        self.fail_profile_update = False

    def seed(self, code: str, name: str = "", **extra: Any) -> None:
        self.agents[code] = {
            "agent_code": code,
            "name": name or code,
            "description": extra.pop("description", f"{code} 描述"),
            **extra,
        }

    async def list_agents(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        keyword: str | None = None,
        owner: str | None = None,
    ) -> dict[str, Any]:
        items = list(self.agents.values())
        return {"items": items[offset:offset + limit], "total": len(items)}

    async def get_agent(self, agent_code: str) -> dict[str, Any]:
        if agent_code not in self.agents:
            raise ManageClientError(404, "agent_not_found")
        return dict(self.agents[agent_code])

    async def create_agent(
        self,
        agent_code: str,
        payload: dict[str, Any],
        *,
        operator: str | None = None,
    ) -> dict[str, Any]:
        if agent_code == self.fail_create_code:
            raise ManageClientError(400, "create_failed")
        if agent_code in self.agents:
            raise ManageClientError(409, "agent_exists")
        self.created.append((agent_code, dict(payload)))
        record = {"agent_code": agent_code, "created_by": operator, **payload}
        self.agents[agent_code] = record
        return dict(record)

    async def update_profile(
        self, agent_code: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        if self.fail_profile_update:
            raise ManageClientError(400, "profile_failed")
        self.profile_updates.append((agent_code, dict(payload)))
        profile = self.profiles.setdefault(
            agent_code, {"config": {}, "skills": [], "tools": []}
        )
        for key, value in payload.items():
            if key == "config":
                profile.setdefault("config", {}).update(value or {})
            else:
                profile[key] = value
        return dict(profile)

    async def delete_agent(self, agent_code: str) -> None:
        self.deleted.append(agent_code)
        self.agents.pop(agent_code, None)
        self.profiles.pop(agent_code, None)


def _seed_agents(service: _FakeAgentService) -> None:
    service.seed("planner", "规划者")
    service.seed("analyst", "分析师")
    service.seed("writer", "撰写者")


class TestOrchestrationService(unittest.TestCase):
    def setUp(self) -> None:
        self.client = _FakeManageClient()
        self.agents = _FakeAgentService()
        _seed_agents(self.agents)
        self.repository = InMemoryProductRepository()
        self.service = OrchestrationService(
            self.client, self.agents, self.repository
        )

    def test_create_generates_intent_and_mapping_then_lists_view(self) -> None:
        view = asyncio.run(self.service.create_orchestration({
            "name": "研究报告",
            "description": "分析并成稿",
            "pattern_type": "PIPELINE_SEQUENTIAL",
            "sub_agent_names": ["analyst", "writer"],
            "agent": "planner",
            "typical_questions": ["写报告", "写报告"],
        }))
        self.assertTrue(view["intent_type"].startswith("ORCH."))
        self.assertEqual(view["pattern_type"], "PIPELINE_SEQUENTIAL")
        self.assertEqual(view["agent"], "planner")
        self.assertEqual(view["sub_agent_names"], ["analyst", "writer"])
        self.assertEqual([p["name"] for p in view["participants"]], ["分析师", "撰写者"])
        self.assertEqual(view["main_agent"]["name"], "规划者")
        self.assertEqual(view["typical_questions"], ["写报告"])
        self.assertEqual(
            [call[1] for call in self.client.calls], ["intents", "intent-skill-mappings"]
        )
        listing = asyncio.run(self.service.list_orchestrations())
        self.assertEqual(listing["total"], 1)
        self.assertEqual(listing["items"][0]["intent_type"], view["intent_type"])

        refs = asyncio.run(self.service.find_agent_references("analyst"))
        self.assertEqual(refs, [{"intent_type": view["intent_type"], "name": "研究报告"}])
        index = asyncio.run(self.service.member_index())
        self.assertEqual(index["planner"], [view["intent_type"]])
        self.assertEqual(index["writer"], [view["intent_type"]])

    def test_scene_code_round_trip_and_unscoped_default(self) -> None:
        view = asyncio.run(self.service.create_orchestration({
            "name": "场景编排",
            "scene_code": "P2024146",
            "pattern_type": "ROUTING",
            "sub_agent_names": ["analyst", "writer"],
        }, operator="u1"))
        self.assertEqual(view["scene_code"], "P2024146")
        self.assertEqual(
            asyncio.run(self.service.get_orchestration(view["intent_type"]))["scene_code"],
            "P2024146",
        )
        self.assertEqual(
            asyncio.run(self.service.list_orchestrations())["items"][0]["scene_code"],
            "P2024146",
        )
        # 存量/未带场景码的编排归 unscoped，且 scene_code 不写进 SDK intent 载荷
        plain = asyncio.run(self.service.create_orchestration({
            "name": "无归属编排",
            "pattern_type": "ROUTING",
            "sub_agent_names": ["analyst"],
        }, operator="u1"))
        self.assertEqual(plain["scene_code"], "unscoped")
        intent_calls = [c for c in self.client.calls if c[1] == "intents" and c[0] == "create"]
        self.assertTrue(all("scene_code" not in c[2] for c in intent_calls))

    def test_create_rolls_back_intent_when_mapping_write_fails(self) -> None:
        self.client.fail_mapping_create = True
        with self.assertRaises(OrchestrationError) as ctx:
            asyncio.run(self.service.create_orchestration({
                "name": "失败编排",
                "pattern_type": "PIPELINE_PARALLEL",
                "sub_agent_names": ["analyst", "writer"],
            }))
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(self.client.intents, {})
        self.assertEqual(self.client.calls[-1][0], "delete")

    def test_pattern_and_member_validation(self) -> None:
        cases = [
            ({"name": "x", "pattern_type": "SINGLE_AGENT", "sub_agent_names": ["analyst"]}, 422),
            ({"name": "x", "pattern_type": "SUPERVISOR", "sub_agent_names": ["analyst"]}, 422),
            ({"name": "x", "pattern_type": "GRAPH", "sub_agent_names": ["analyst"]}, 422),
            ({"name": "x", "pattern_type": "UNKNOWN", "sub_agent_names": ["analyst"]}, 422),
            ({"name": "x", "pattern_type": "ROUTING", "sub_agent_names": []}, 422),
            ({"name": "x", "pattern_type": "MSGHUB", "sub_agent_names": ["analyst"]}, 422),
            ({"name": "x", "pattern_type": "ROUTING", "sub_agent_names": ["missing"]}, 422),
            ({"name": "x", "pattern_type": "ROUTING", "sub_agent_names": ["analyst"], "agent": "missing"}, 422),
            ({"name": "x", "pattern_type": "ROUTING", "sub_agent_names": ["analyst"], "max_rounds": 2}, 422),
            ({"name": "x", "pattern_type": "TODO_LIST", "sub_agent_names": ["analyst"]}, 422),
            ({"name": "", "pattern_type": "ROUTING", "sub_agent_names": ["analyst"]}, 422),
        ]
        for payload, status in cases:
            with self.subTest(payload=payload):
                with self.assertRaises(OrchestrationError) as ctx:
                    asyncio.run(self.service.create_orchestration(payload))
                self.assertEqual(ctx.exception.status_code, status)
        self.assertEqual(self.client.intents, {})

    def test_update_syncs_mapping_agent_and_delete_guards_non_orchestration(self) -> None:
        view = asyncio.run(self.service.create_orchestration({
            "name": "路由编排",
            "pattern_type": "ROUTING",
            "sub_agent_names": ["analyst", "writer"],
            "agent": "analyst",
        }))
        intent_type = view["intent_type"]
        updated = asyncio.run(self.service.update_orchestration(intent_type, {
            "name": "新名称",
            "pattern_type": "DEBATE",
            "sub_agent_names": ["analyst", "writer"],
            "agent": "writer",
            "max_rounds": 4,
        }))
        self.assertEqual(updated["name"], "新名称")
        self.assertEqual(updated["pattern_type"], "DEBATE")
        self.assertEqual(updated["max_rounds"], 4)
        self.assertEqual(updated["agent"], "writer")
        update_call = next(
            call for call in self.client.calls if call[0] == "update"
        )
        self.assertEqual(update_call[2]["agent"], "writer")

        self.client.intents["SINGLE"] = {
            "intentType": "SINGLE",
            "intentName": "单智能体",
            "patternType": "SINGLE_AGENT",
            "subAgentNames": [],
        }
        with self.assertRaises(OrchestrationError) as ctx:
            asyncio.run(self.service.delete_orchestration("SINGLE"))
        self.assertEqual(ctx.exception.status_code, 404)
        with self.assertRaises(OrchestrationError):
            asyncio.run(self.service.get_orchestration("SINGLE"))

        asyncio.run(self.service.delete_orchestration(intent_type))
        self.assertNotIn(intent_type, self.client.intents)

    def test_pattern_metadata_covers_seven_executable_modes(self) -> None:
        self.assertEqual(
            EXECUTABLE_PATTERNS,
            {
                "ROUTING",
                "PIPELINE_SEQUENTIAL",
                "PIPELINE_PARALLEL",
                "PIPELINE_LOOP",
                "MSGHUB",
                "DEBATE",
                "TODO_LIST",
            },
        )


class _FakeOrchFactoryService:
    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.counter = 0

    async def create_orchestration(
        self, payload: dict[str, Any], *, operator: str | None = None
    ) -> dict[str, Any]:
        self.counter += 1
        self.created.append(dict(payload))
        return {
            "intent_type": f"ORCH.T{self.counter}",
            "name": payload["name"],
            "description": payload.get("description", ""),
            "pattern_type": payload["pattern_type"],
            "sub_agent_names": payload["sub_agent_names"],
            "agent": payload.get("agent", ""),
            "max_rounds": payload.get("max_rounds"),
        }

    async def delete_orchestration(self, intent_type: str) -> None:
        self.deleted.append(intent_type)


class TestAgentFactory(unittest.TestCase):
    def setUp(self) -> None:
        self.agents = _FakeAgentService()
        self.orch = _FakeOrchFactoryService()
        self.repo = InMemoryProductRepository()
        self._patches = [
            patch.object(agent_factory, "_service", return_value=self.agents),
            patch.object(
                agent_factory, "_orchestration_service", return_value=self.orch
            ),
            patch.object(agent_factory, "_operator", return_value="alice"),
            patch.object(
                agent_factory,
                "_skill_service",
                side_effect=lambda client: SkillService(
                    client, repository=self.repo
                ),
            ),
            patch.object(agent_factory, "record_first_version", return_value=None),
        ]

        async def record_version(code: str) -> None:
            return None

        self.record_version = record_version
        self._patches[-1] = patch.object(
            agent_factory, "record_first_version", side_effect=record_version
        )
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()

    def test_auto_pattern_rules(self) -> None:
        self.assertEqual(agent_factory.auto_select_pattern("任意", 1), "SINGLE_AGENT")
        self.assertEqual(agent_factory.auto_select_pattern("任意", 2), "PIPELINE_PARALLEL")
        self.assertEqual(
            agent_factory.auto_select_pattern("请正反方辩论", 2), "DEBATE"
        )
        self.assertEqual(
            agent_factory.auto_select_pattern("群聊讨论一下", 1), "SINGLE_AGENT"
        )
        self.assertEqual(
            agent_factory.auto_select_pattern("把任务拆解成子任务", 2), "TODO_LIST"
        )

    def test_creator_tool_bound_to_builtin_agent(self) -> None:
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
            (agent_factory.TOOL_NAME, [AGENT_CREATOR_CODE]), bindings
        )
        self.assertEqual(
            len([b for b in bindings if b[0] == agent_factory.TOOL_NAME]), 1
        )

    def test_single_agent_creation_returns_generated_code(self) -> None:
        result = json.loads(asyncio.run(agent_factory.create_agent_app(
            requirement="做个请假助手",
            name="请假助手",
            description="处理请假",
            pattern_type="AUTO",
            members=[{
                "name": "请假助手",
                "description": "处理请假",
                "system_prompt": "你是请假助手",
            }],
        )))
        self.assertTrue(result["success"])
        self.assertEqual(result["pattern_type"], "SINGLE_AGENT")
        self.assertTrue(result["agent_code"].startswith("unscoped_"))
        self.assertEqual(self.orch.created, [])
        self.assertEqual(len(self.agents.agents), 1)

    def test_auto_orchestration_creates_members_and_intent(self) -> None:
        result = json.loads(asyncio.run(agent_factory.create_agent_app(
            requirement="请专家并行分析后汇总报告",
            name="研究报告",
            description="多角度分析",
            pattern_type="AUTO",
            members=[
                {"name": "分析师", "system_prompt": "分析数据"},
                {"name": "Writer", "system_prompt": "撰写报告"},
            ],
            main_agent_index=0,
        )))
        self.assertTrue(result["success"])
        self.assertEqual(result["pattern_type"], "PIPELINE_PARALLEL")
        self.assertEqual(result["intent_type"], "ORCH.T1")
        self.assertEqual(len(result["agent_codes"]), 2)
        self.assertTrue(all(c.startswith("unscoped_") for c in result["agent_codes"]))
        payload = self.orch.created[0]
        self.assertEqual(payload["sub_agent_names"], result["agent_codes"])
        self.assertEqual(payload["agent"], result["agent_codes"][0])

    def test_preassembled_pattern_rejected_and_rollback_on_failure(self) -> None:
        result = json.loads(asyncio.run(agent_factory.create_agent_app(
            requirement="x",
            name="预装配",
            members=[{"name": "A", "system_prompt": "a"}, {"name": "B", "system_prompt": "b"}],
            pattern_type="SUPERVISOR",
        )))
        self.assertFalse(result["success"])
        self.assertEqual(self.agents.created, [])

        self.agents.fail_create_code = "unscoped_second"
        # 强制第二个成员创建失败：初始 code 冲突后重试名改为随机码，
        # 因此改为让创建第 2 次抛错。
        calls = {"n": 0}
        origin = self.agents.create_agent

        async def flaky_create(agent_code, payload, *, operator=None):
            calls["n"] += 1
            if calls["n"] == 2:
                raise ManageClientError(400, "second_member_failed")
            return await origin(agent_code, payload, operator=operator)

        self.agents.fail_create_code = None
        self.agents.create_agent = flaky_create  # type: ignore[method-assign]
        failed = json.loads(asyncio.run(agent_factory.create_agent_app(
            requirement="并行分析",
            name="失败群组",
            members=[
                {"name": "A", "system_prompt": "a"},
                {"name": "B", "system_prompt": "b"},
            ],
            pattern_type="PIPELINE_PARALLEL",
        )))
        self.assertFalse(failed["success"])
        self.assertEqual(len(self.agents.deleted), 1)
        self.assertEqual(self.orch.created, [])

    def test_member_creation_writes_profile_whitelist_and_workspace(self) -> None:
        env = {"WORKSPACE_BACKEND": "local", "WORKSPACE_ISOLATION": "session"}
        with patch.dict("os.environ", env, clear=False):
            result = json.loads(asyncio.run(agent_factory.create_agent_app(
                requirement="做个文档助手",
                name="文档助手",
                description="处理文档",
                pattern_type="SINGLE_AGENT",
                members=[{
                    "name": "文档助手",
                    "system_prompt": "处理文档",
                    "skills": ["doc-processing"],
                    "tools": ["mcp-a"],
                    "workspace": False,
                }],
            )))
        self.assertTrue(result["success"])
        code = result["agent_code"]
        profile = self.agents.profiles[code]
        self.assertEqual(profile["skills"], ["doc-processing"])
        self.assertEqual(profile["tools"], ["mcp-a"])
        self.assertIsNone(profile["config"]["workspace"])

    def test_member_default_workspace_when_undeclared(self) -> None:
        env = {"WORKSPACE_BACKEND": "opentrek_http", "WORKSPACE_ISOLATION": "session"}
        with patch.dict("os.environ", env, clear=False):
            result = json.loads(asyncio.run(agent_factory.create_agent_app(
                requirement="默认配置",
                name="默认助手",
                description="默认",
                pattern_type="SINGLE_AGENT",
                members=[{"name": "默认助手", "system_prompt": "默认"}],
            )))
        self.assertTrue(result["success"])
        code = result["agent_code"]
        update_payload = self.agents.profile_updates[0][1]
        self.assertNotIn("skills", update_payload)
        self.assertNotIn("tools", update_payload)
        profile = self.agents.profiles[code]
        self.assertEqual(
            profile["config"]["workspace"],
            {"enabled": True, "backend": "opentrek_http", "isolation": "session"},
        )

    def test_profile_write_failure_rolls_back_created_agents(self) -> None:
        self.agents.fail_profile_update = True
        result = json.loads(asyncio.run(agent_factory.create_agent_app(
            requirement="失败回滚",
            name="失败应用",
            members=[{"name": "A", "system_prompt": "a"}],
            pattern_type="SINGLE_AGENT",
        )))
        self.assertFalse(result["success"])
        self.assertEqual(self.agents.agents, {})
        self.assertEqual(self.agents.profiles, {})
        self.assertEqual(len(self.agents.deleted), 1)


if __name__ == "__main__":
    unittest.main()
