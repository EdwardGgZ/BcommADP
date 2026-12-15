"""团队成员关系契约测试。

成员关系以 ``(团队 agent_code, 成员 agent_code)`` 唯一，成员资料由 SDK 目录补齐；
这里用内存仓储 + 桩目录验证邀请、重复邀请、归属守卫与移除。
"""

from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from bocomadp.products import team
from bocomadp.products.store import reset_product_repository

INDEX = {
    "member-a": {
        "agentCode": "member-a",
        "agentName": "成员A",
        "description": "成员A描述",
        "systemPrompt": "你是成员A",
        "modelName": "deepseek-v4",
    },
    "member-b": {
        "agentCode": "member-b",
        "agentName": "成员B",
    },
}


async def _fake_index() -> dict:
    return INDEX


class TestTeamMembers(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["BOCOMADP_STORAGE_BACKEND"] = "memory"
        reset_product_repository()
        self._patch = patch.object(team, "_agent_index", new=_fake_index)
        self._patch.start()

    def tearDown(self) -> None:
        self._patch.stop()
        reset_product_repository()

    def test_invite_then_list_enriches_member_profile(self) -> None:
        async def run() -> None:
            created = await team.invite_member(
                "team-x", {"member_agent_code": "member-a", "origin": "invited"}
            )
            listed = await team.list_members("team-x")

            self.assertEqual(created["member_agent_code"], "member-a")
            self.assertEqual(created["origin"], "invited")
            self.assertEqual(created["name"], "成员A")
            self.assertEqual(listed["total"], 1)
            item = listed["items"][0]
            self.assertEqual(item["team_agent_code"], "team-x")
            self.assertEqual(item["member_agent_code"], "member-a")
            self.assertEqual(item["model_name"], "deepseek-v4")
            self.assertEqual(item["system_prompt"], "你是成员A")

        asyncio.run(run())

    def test_duplicate_member_rejected(self) -> None:
        async def run() -> None:
            await team.invite_member("team-x", {"member_agent_code": "member-a"})
            with self.assertRaises(HTTPException) as caught:
                await team.invite_member("team-x", {"member_agent_code": "member-a"})
            self.assertEqual(caught.exception.status_code, 409)

        asyncio.run(run())

    def test_self_membership_rejected(self) -> None:
        async def run() -> None:
            with self.assertRaises(HTTPException) as caught:
                await team.invite_member("team-x", {"member_agent_code": "team-x"})
            self.assertEqual(caught.exception.status_code, 400)

        asyncio.run(run())

    def test_unknown_member_rejected(self) -> None:
        async def run() -> None:
            with self.assertRaises(HTTPException) as caught:
                await team.invite_member("team-x", {"member_agent_code": "ghost"})
            self.assertEqual(caught.exception.status_code, 404)

        asyncio.run(run())

    def test_delete_requires_membership_of_that_team(self) -> None:
        async def run() -> None:
            created = await team.invite_member(
                "team-x", {"member_agent_code": "member-a"}
            )
            with self.assertRaises(HTTPException) as caught:
                await team.delete_member("team-y", created["id"])
            self.assertEqual(caught.exception.status_code, 404)

            await team.delete_member("team-x", created["id"])
            self.assertEqual((await team.list_members("team-x"))["total"], 0)

        asyncio.run(run())
