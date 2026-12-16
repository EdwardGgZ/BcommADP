"""智能体查询与维护运行期工具单元测试。"""

from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import patch

from bocomadp.products import agent_manage_tools
from bocomadp.products.store import InMemoryProductRepository
from bocomadp.sdk.manage_client import ManageClientError
from bocomadp.services.skill_service import SkillService


class _FakeManageClient:
    def __init__(self) -> None:
        self.agents: dict[str, dict] = {
            "agent-1": {
                "agent_code": "agent-1",
                "agent_name": "助手A",
                "description": "desc",
                "system_prompt": "prompt",
                "model_name": "",
                "local_tools": ["platform_knowledge_search"],
                "created_by": "alice",
            }
        }
        self.profiles: dict[str, dict] = {
            "agent-1": {
                "agentCode": "agent-1",
                "agent": {
                    "agent_code": "agent-1",
                    "agent_name": "助手A",
                    "local_tools": ["platform_knowledge_search"],
                },
                "config": {"workspace": {"enabled": True, "backend": "local", "isolation": "session"}},
                "skills": [{"skill_code": "doc-processing", "skill_name": "doc-processing"}],
                "tools": [{"tool_code": "mcp-a", "tool_name": "mcp-a", "tool_filter": None}],
            }
        }
        self.updates: list[dict] = []
        self.profile_updates: list[dict] = []

    async def list_agents(self, **kwargs):
        return {"items": list(self.agents.values()), "total": len(self.agents)}

    async def get_agent(self, code: str):
        return {"item": self.agents[code]}

    async def update_agent(self, code: str, payload: dict):
        self.updates.append({"code": code, "payload": dict(payload)})
        record = self.agents.setdefault(code, {"agent_code": code})
        for key, value in payload.items():
            record[key] = value
        profile = self.profiles[code]
        profile["agent"].update(
            {k: v for k, v in payload.items() if k != "local_tools"}
        )
        if "local_tools" in payload:
            profile["agent"]["local_tools"] = payload["local_tools"]
        return {"item": record}

    async def get_profile(self, code: str):
        profile = self.profiles[code]
        return {
            "agentCode": profile["agentCode"],
            "agent": profile["agent"],
            "config": profile["config"],
            "skills": profile["skills"],
            "tools": profile["tools"],
        }

    async def update_profile(self, code: str, payload: dict):
        self.profile_updates.append({"code": code, "payload": dict(payload)})
        profile = self.profiles[code]
        if "skills" in payload:
            profile["skills"] = [
                {"skill_code": code, "skill_name": code}
                for code in payload["skills"]
            ]
        if "tools" in payload:
            profile["tools"] = [
                {"tool_code": item, "tool_name": item, "tool_filter": None}
                if isinstance(item, str)
                else item
                for item in payload["tools"]
            ]
        if "config" in payload:
            profile["config"].update(payload["config"])
        return {"ok": True}

    async def list_resources(self, resource: str, **kwargs):
        if resource != "tools":
            raise AssertionError(resource)
        return {
            "items": [
                {
                    "toolCode": "mcp-a",
                    "toolName": "工具A",
                    "description": "descA",
                    "toolType": "mcp",
                    "status": 1,
                }
            ],
            "total": 1,
        }

    async def list_local_tools(self):
        return {
            "items": [
                {
                    "toolCode": "platform_knowledge_search",
                    "toolType": "local_func",
                    "displayName": "知识检索",
                    "description": "检索知识",
                }
            ],
            "total": 1,
        }


class AgentManageToolsTests(unittest.TestCase):
    def _run(self, coro):
        client = _FakeManageClient()
        repo = InMemoryProductRepository()
        with patch.object(agent_manage_tools, "_client", return_value=client), patch.object(
            agent_manage_tools, "_operator", return_value="alice"
        ), patch.object(
            agent_manage_tools,
            "_skill_service",
            side_effect=lambda c: SkillService(c, repository=repo),
        ):
            result = json.loads(asyncio.run(coro()))
        return client, result

    def test_list_and_get_agent_use_snake_case_agent_code(self) -> None:
        client, listed = self._run(
            lambda: agent_manage_tools.list_agents()
        )
        self.assertTrue(listed["success"])
        self.assertEqual(listed["items"][0]["agent_code"], "agent-1")

        _, detail = self._run(
            lambda: agent_manage_tools.get_agent("agent-1")
        )
        self.assertTrue(detail["success"])
        self.assertEqual(detail["agent_code"], "agent-1")
        self.assertEqual(detail["skills"][0]["skill_code"], "doc-processing")
        self.assertEqual(detail["tools"][0]["tool_code"], "mcp-a")

    def test_update_agent_persists_scalar_and_profile(self) -> None:
        env = {"WORKSPACE_BACKEND": "local", "WORKSPACE_ISOLATION": "session"}
        with patch.dict("os.environ", env, clear=False):
            client, updated = self._run(
                lambda: agent_manage_tools.update_agent(
                    "agent-1",
                    name="新名称",
                    skills=["data-analysis"],
                    tools=["mcp-a", "mcp-b"],
                    workspace=False,
                )
            )
        self.assertTrue(updated["success"])
        self.assertEqual(client.updates[0]["payload"], {"agent_name": "新名称"})
        profile_payload = client.profile_updates[0]["payload"]
        self.assertEqual(profile_payload["skills"], ["data-analysis"])
        self.assertEqual(profile_payload["tools"], ["mcp-a", "mcp-b"])
        self.assertEqual(
            profile_payload["config"]["workspace"],
            None,
        )
        self.assertEqual(updated["agent"]["name"], "新名称")
        self.assertIsNone(updated["config"]["workspace"])

    def test_list_tools_for_agent_returns_bound_and_available(self) -> None:
        _, result = self._run(
            lambda: agent_manage_tools.list_tools_for_agent("agent-1")
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["tools"][0]["tool_code"], "mcp-a")
        self.assertEqual(result["local_tools"], ["platform_knowledge_search"])
        self.assertEqual(result["available_tools"][0]["tool_code"], "mcp-a")
        self.assertEqual(
            result["available_local_tools"][0]["display_name"], "知识检索"
        )

    def test_set_agent_tools_replaces_bindings(self) -> None:
        client, result = self._run(
            lambda: agent_manage_tools.set_agent_tools(
                "agent-1",
                tools=["mcp-b"],
                local_tools=["platform_online_search"],
            )
        )
        self.assertTrue(result["success"])
        self.assertEqual(client.profile_updates[0]["payload"], {"tools": ["mcp-b"]})
        self.assertEqual(
            client.updates[0]["payload"], {"local_tools": ["platform_online_search"]}
        )
        self.assertEqual(result["tools"][0]["tool_code"], "mcp-b")
        self.assertEqual(result["local_tools"], ["platform_online_search"])

        _, empty = self._run(
            lambda: agent_manage_tools.set_agent_tools("agent-1")
        )
        self.assertFalse(empty["success"])

    def test_manage_errors_return_success_false(self) -> None:
        class _Failing(_FakeManageClient):
            async def get_agent(self, code: str):
                raise ManageClientError(404, "agent_not_found")

            async def get_profile(self, code: str):
                raise ManageClientError(404, "agent_not_found")

        with patch.object(
            agent_manage_tools, "_client", return_value=_Failing()
        ), patch.object(agent_manage_tools, "_operator", return_value="alice"):
            result = json.loads(
                asyncio.run(agent_manage_tools.get_agent("missing"))
            )
        self.assertFalse(result["success"])
        self.assertIn("agent_not_found", result["error"])

    def test_tool_specs_registered_as_creator_tools(self) -> None:
        from bocomadp.products import agent_tools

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
        names = {name for name, codes in bindings if codes == ["_agent-creator"]}
        for spec_name in agent_manage_tools.TOOL_NAMES:
            self.assertIn(spec_name, names)


if __name__ == "__main__":
    unittest.main()
