"""运行期技能工具单元测试（不依赖真实 SDK/文件系统）。"""

from __future__ import annotations

import asyncio
import io
import json
import unittest
import zipfile
from typing import Any
from unittest.mock import patch

from bocomadp.products import skill_tools
from bocomadp.products.store import InMemoryProductRepository
from bocomadp.services.skill_service import SkillService


class _FakeManageClient:
    def __init__(self, owners: dict[str, str] | None = None) -> None:
        self.created: list[dict[str, Any]] = []
        self.bound: list[tuple[str, str]] = []
        self.agents = {
            "agent-1": owners.get("agent-1", "alice")
            if owners
            else "alice"
        }
        if owners:
            self.agents = dict(owners)
        self.public_items: list[dict[str, Any]] = []

    async def list_resources(self, resource: str, keyword: str | None = None, **kwargs):
        return {"items": list(self.public_items), "total": len(self.public_items)}

    async def create_resource(self, resource: str, payload: dict, *, operator=None):
        self.created.append(payload)
        return {"item": payload}

    async def get_agent(self, agent_code: str):
        owner = self.agents.get(agent_code)
        if owner is None:
            from bocomadp.sdk.manage_client import ManageClientError

            raise ManageClientError(404, "agent_not_found")
        return {
            "item": {
                "agentCode": agent_code,
                "createdBy": owner,
            }
        }

    async def get_profile(self, agent_code: str):
        return {"skills": []}

    async def update_profile(self, agent_code: str, payload: dict):
        return {"ok": True}

    async def bind_skills_via_profile(self, agent_code: str, skill_codes: list[str]):
        self.bound.append((agent_code, skill_codes[0]))
        return {"ok": True}

    async def bind_skill_via_profile(
        self, agent_code: str, skill_code: str, skill_name: str | None = None
    ):
        self.bound.append((agent_code, skill_code))
        return {"ok": True}

    async def unbind_skill_via_profile(self, agent_code: str, skill_code: str):
        self.bound.append((agent_code, f"-{skill_code}"))
        return {"ok": True}


class _FakeHub:
    def __init__(self, raw: bytes) -> None:
        self.raw = raw
        self.login_names: list[str] = []

    async def download_archive(
        self,
        name: str,
        *,
        namespace_slug="Global",
        channel="",
        version=None,
        login_name="",
    ) -> tuple[str, bytes]:
        self.login_names.append(login_name)
        return "zip", self.raw


def _session(user_id: str, login_name: str | None = None):
    class _Ctx:
        def user_id(self) -> str:
            return user_id

        def login_name(self) -> str:
            return user_id if login_name is None else login_name

    return _Ctx()


class SkillToolsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = _FakeManageClient()
        self.repo = InMemoryProductRepository()
        self.service = SkillService(
            self.client,
            repository=self.repo,
            hub=_FakeHub(b""),
        )
        self._patches = [
            patch.object(skill_tools, "_service", return_value=self.service),
            patch.object(
                skill_tools,
                "get_session_context",
                return_value=_session("alice", "oa_alice"),
            ),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in reversed(self._patches):
            item.stop()

    def test_create_and_bind_private_skill_without_touching_public_library(self) -> None:
        created = json.loads(
            asyncio.run(
                skill_tools.create_skill(
                    "report-skill",
                    content="# 研报技能\n\n生成研报。",
                    skill_name="研报技能",
                    description="写研报",
                )
            )
        )
        self.assertTrue(created["success"])
        self.assertEqual(created["skill"]["skill_code"], "report-skill")
        self.assertTrue(created["skill"]["private"])
        # 不写 SDK 公共技能库与共享目录
        self.assertEqual(self.client.created, [])
        records = asyncio.run(
            self.repo.list("skills", filters={"user_id": "alice", "name": "report-skill"})
        )
        self.assertEqual(len(records), 1)

        bound = json.loads(
            asyncio.run(
                skill_tools.bind_skill("agent-1", "report-skill", action="bind")
            )
        )
        self.assertTrue(bound["success"])
        self.assertEqual(self.client.bound, [])
        bindings = asyncio.run(
            self.repo.list("agent_skills", filters={"agent_code": "agent-1"})
        )
        self.assertEqual(len(bindings), 1)
        self.assertEqual(bindings[0]["skill_code"], "report-skill")
        self.assertEqual(bindings[0]["user_id"], "alice")

        loaded = json.loads(
            asyncio.run(skill_tools.get_skill("report-skill"))
        )
        self.assertTrue(loaded["success"])
        self.assertIn("生成研报", loaded["skill"]["markdown"])

        unbound = json.loads(
            asyncio.run(
                skill_tools.bind_skill("agent-1", "report-skill", action="unbind")
            )
        )
        self.assertTrue(unbound["success"])
        self.assertEqual(
            asyncio.run(
                self.repo.list("agent_skills", filters={"agent_code": "agent-1"})
            ),
            [],
        )

    def test_private_bind_rejects_agent_of_other_owner(self) -> None:
        asyncio.run(
            skill_tools.create_skill("private-s", content="# s\n")
        )
        self.client.agents["other-agent"] = "bob"
        denied = json.loads(
            asyncio.run(
                skill_tools.bind_skill("other-agent", "private-s", action="bind")
            )
        )
        self.assertFalse(denied["success"])
        self.assertIn("无权", denied["error"])

    def test_install_from_hub_lands_in_private_space(self) -> None:
        markdown = "---\nname: hub-skill\ndescription: 市场技能\n---\n# hub\n"
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("hub-skill/SKILL.md", markdown)
            archive.writestr("hub-skill/scripts/run.py", "print(1)\n")
        self.service._hub = _FakeHub(buffer.getvalue())
        installed = json.loads(
            asyncio.run(skill_tools.install_skill("hub-skill", name="市场技能"))
        )
        self.assertTrue(installed["success"])
        self.assertTrue(installed["skill"]["private"])
        self.assertEqual(self.client.created, [])
        self.assertEqual(self.service._hub.login_names, ["oa_alice"])
        records = asyncio.run(
            self.repo.list("skills", filters={"user_id": "alice", "name": "hub-skill"})
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["payload"]["source"], "skillhub")

    def test_bind_public_skill_uses_sdk_profile(self) -> None:
        self.client.public_items = [{"skillCode": "public-skill"}]
        # private 未命中时按公共技能绑定
        result = json.loads(
            asyncio.run(
                skill_tools.bind_skill("agent-1", "public-skill", action="bind")
            )
        )
        self.assertTrue(result["success"])
        self.assertEqual(self.client.bound, [("agent-1", "public-skill")])

    def test_runtime_skills_only_expose_owner_bindings(self) -> None:
        asyncio.run(skill_tools.create_skill("mine", content="# mine\n"))
        asyncio.run(skill_tools.bind_skill("agent-1", "mine", action="bind"))
        mine = asyncio.run(self.service.runtime_skills_for("alice", "agent-1"))
        self.assertEqual([item["skill_code"] for item in mine], ["mine"])
        self.assertEqual(asyncio.run(self.service.runtime_skills_for("bob", "agent-1")), [])


if __name__ == "__main__":
    unittest.main()
