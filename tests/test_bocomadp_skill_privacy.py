"""私有技能生命周期、发布与中间件注入测试。"""

from __future__ import annotations

import asyncio
import unittest
from typing import Any
from unittest.mock import patch

from bocomadp.products.store import InMemoryProductRepository
from bocomadp.services.skill_service import (
    SkillConflictError,
    SkillForbiddenError,
    SkillService,
)


class _FakeManageClient:
    def __init__(self) -> None:
        self.created: list[tuple[str, dict[str, Any], str | None]] = []
        self.deleted: list[str] = []
        self.profiles: dict[str, dict[str, Any]] = {}
        self.profile_updates: list[tuple[str, dict[str, Any]]] = []
        self.owners: dict[str, str] = {"agent-1": "alice", "agent-2": "bob"}

    async def list_resources(self, resource: str, **kwargs: Any) -> dict[str, Any]:
        return {"items": [], "total": 0}

    async def create_resource(
        self, resource: str, payload: dict[str, Any], *, operator: str | None = None
    ) -> dict[str, Any]:
        self.created.append((resource, dict(payload), operator))
        return {"item": payload}

    async def delete_resource(self, resource: str, *codes: str) -> None:
        self.deleted.append(codes[-1] if codes else resource)

    async def get_agent(self, agent_code: str) -> dict[str, Any]:
        return {
            "item": {
                "agentCode": agent_code,
                "createdBy": self.owners[agent_code],
            }
        }

    async def get_profile(self, agent_code: str) -> dict[str, Any]:
        return self.profiles.get(agent_code, {"skills": []})

    async def update_profile(
        self, agent_code: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self.profile_updates.append((agent_code, dict(payload)))
        self.profiles[agent_code] = dict(payload)
        return {"ok": True}

    async def bind_skill_via_profile(
        self, agent_code: str, skill_code: str, skill_name: str | None = None
    ) -> dict[str, Any]:
        return {"ok": True}

    async def unbind_skill_via_profile(
        self, agent_code: str, skill_code: str
    ) -> dict[str, Any]:
        return {"ok": True}


class PrivateSkillLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = _FakeManageClient()
        self.repo = InMemoryProductRepository()
        self.service = SkillService(
            self.client,
            repository=self.repo,
        )

    def test_private_skill_isolated_per_user_and_bind_checks_owner(self) -> None:
        asyncio.run(
            self.service.create_private_skill(
                "alice", "sql-review", markdown="# sql\n"
            )
        )
        self.assertEqual(
            asyncio.run(
                self.service.list_my_skills("bob", None)
            )["items"],
            [],
        )
        with self.assertRaises(SkillForbiddenError):
            asyncio.run(
                self.service.bind_private("alice", "agent-2", "sql-review")
            )
        bound = asyncio.run(
            self.service.bind_private("alice", "agent-1", "sql-review")
        )
        self.assertTrue(bound["bound"])
        skills = asyncio.run(self.service.runtime_skills_for("alice", "agent-1"))
        self.assertEqual([item["skill_code"] for item in skills], ["sql-review"])
        self.assertEqual(
            asyncio.run(self.service.runtime_skills_for("bob", "agent-1")), []
        )

    def test_duplicate_and_public_collision(self) -> None:
        asyncio.run(
            self.service.create_private_skill("alice", "dup", markdown="# a\n")
        )
        with self.assertRaises(SkillConflictError):
            asyncio.run(
                self.service.create_private_skill("alice", "dup", markdown="# b\n")
            )

        async def public_list(*args: Any, **kwargs: Any) -> dict[str, Any]:
            return {"items": [{"skillCode": "public-skill"}], "total": 1}

        self.client.list_resources = public_list  # type: ignore[method-assign]
        with self.assertRaises(SkillConflictError):
            asyncio.run(
                self.service.create_private_skill(
                    "alice", "public-skill", markdown="# c\n"
                )
            )

    def test_delete_private_skill_removes_bindings(self) -> None:
        asyncio.run(
            self.service.create_private_skill("alice", "temp", markdown="# t\n")
        )
        asyncio.run(self.service.bind_private("alice", "agent-1", "temp"))
        asyncio.run(self.service.delete_private_skill("alice", "temp"))
        self.assertEqual(
            asyncio.run(
                self.repo.list("skills", filters={"user_id": "alice", "name": "temp"})
            ),
            [],
        )
        self.assertEqual(asyncio.run(self.repo.list("agent_skills")), [])

    def test_on_system_prompt_injects_only_bound_private_skills(self) -> None:
        from runtime.middlewares.private_skills import (
            PrivateSkillsMiddleware,
            validate_params,
        )

        repo = InMemoryProductRepository()
        client = _FakeManageClient()
        service = SkillService(
            client, repository=repo
        )
        asyncio.run(
            service.create_private_skill(
                "alice", "my-skill", markdown="# 私有技能正文\n步骤一"
            )
        )
        asyncio.run(service.bind_private("alice", "agent-1", "my-skill"))

        ctx = type(
            "Ctx",
            (),
            {"agent_code": "agent-1", "user_id": "alice", "session_id": "s1"},
        )()
        mw = PrivateSkillsMiddleware(ctx, {"max_chars": 1000})
        with patch(
            "bocomadp.products.store.get_product_repository", return_value=repo
        ):
            prompt = asyncio.run(
                mw.on_system_prompt(object(), "BASE PROMPT")
            )
        self.assertIn("BASE PROMPT", prompt)
        self.assertIn("私有技能正文", prompt)
        self.assertIn("my-skill", prompt)

        bob_ctx = type(
            "Ctx",
            (),
            {"agent_code": "agent-1", "user_id": "bob", "session_id": "s2"},
        )()
        with patch(
            "bocomadp.products.store.get_product_repository", return_value=repo
        ):
            bob_prompt = asyncio.run(
                PrivateSkillsMiddleware(bob_ctx, {}).on_system_prompt(
                    object(), "BASE"
                )
            )
        self.assertEqual(bob_prompt, "BASE")
        validate_params({"max_chars": 1000})
        with self.assertRaises(ValueError):
            validate_params({"unknown": 1})


if __name__ == "__main__":
    unittest.main()
