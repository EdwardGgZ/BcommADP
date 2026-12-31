"""平台内置智能体注册与对齐测试（不依赖真实 SDK）。"""

from __future__ import annotations

import asyncio
import os
import unittest
from typing import Any
from unittest.mock import patch

from bocomadp.products import builtin_agents


class _FakeDirectory:
    def __init__(self, profiles: dict[str, dict[str, Any]] | None = None) -> None:
        self.profiles: dict[str, dict[str, Any]] = dict(profiles or {})
        self.saved: list[tuple[str, dict[str, Any], str]] = []

    async def get_profile(self, agent_code: str) -> dict[str, Any] | None:
        return self.profiles.get(agent_code)

    async def save_profile(
        self,
        agent_code: str,
        payload: dict[str, Any],
        *,
        operator: str = "bocomadp",
    ) -> None:
        self.saved.append((agent_code, dict(payload), operator))
        self.profiles[agent_code] = {
            "agent": {
                "agent_code": agent_code,
                **{
                    key: payload[key]
                    for key in payload
                    if key not in ("skills", "config")
                },
            },
            "skills": [{"skill_code": code} for code in payload.get("skills", [])],
            "config": payload.get("config", {}),
        }


class BuiltinAgentAlignmentTests(unittest.TestCase):
    def _run(
        self,
        directory: _FakeDirectory,
        env: dict[str, str] | None = None,
    ) -> None:
        with patch.object(
            builtin_agents, "get_agent_directory", return_value=directory
        ), patch.dict(
            os.environ,
            {
                "ENV": "sit",
                "WORKSPACE_BACKEND": "local",
                "WORKSPACE_ISOLATION": "session",
                **(env or {}),
            },
            clear=False,
        ):
            asyncio.run(builtin_agents.ensure_builtin_agents())

    def test_registers_creator_and_ops_assistant(self) -> None:
        directory = _FakeDirectory()
        self._run(directory, {"WORKSPACE_BACKEND": "opentrek_http"})

        saved = {code: payload for code, payload, _ in directory.saved}
        self.assertEqual(
            set(saved), {"_agent-creator", "_ops-assistant"}
        )

        creator = saved["_agent-creator"]
        self.assertEqual(
            creator["skills"], list(builtin_agents.DEFAULT_SKILL_CODES)
        )
        self.assertEqual(
            creator["config"]["workspace"],
            {"enabled": True, "backend": "opentrek_http", "isolation": "session"},
        )

        ops = saved["_ops-assistant"]
        self.assertEqual(ops["agent_name"], "使用问题排障助手")
        self.assertEqual(ops["agent_type"], "NORMAL")
        self.assertEqual(ops["skills"], [])
        self.assertIsNone(ops["config"]["workspace"])
        self.assertIn("排障", ops["system_prompt"])
        self.assertIn("所有已登录用户", ops["system_prompt"])
        self.assertIn("普通用户", ops["system_prompt"])
        self.assertIn("审核员/管理员", ops["system_prompt"])
        self.assertIn("只读", ops["system_prompt"])

    def test_production_registers_guide_assistant(self) -> None:
        directory = _FakeDirectory()
        self._run(directory, {"ENV": "prd"})

        saved = {code: payload for code, payload, _ in directory.saved}
        self.assertEqual(set(saved), {"_agent-creator", "_ops-assistant"})

        creator = saved["_agent-creator"]
        self.assertEqual(creator["agent_name"], "流程介绍助手")
        self.assertEqual(creator["skills"], [])
        self.assertIsNone(creator["config"]["workspace"])
        self.assertIn("测试环境", creator["system_prompt"])

        ops = saved["_ops-assistant"]
        self.assertIsNone(ops["config"]["workspace"])
        self.assertEqual(ops["skills"], [])

        self._run(directory, {"ENV": "prd"})
        self.assertEqual(len(directory.saved), 2)

    def test_aligns_stale_profile_and_is_idempotent(self) -> None:
        stale = {
            "agent": {
                "agent_name": "旧名称",
                "agent_type": "NORMAL",
                "description": "旧描述",
                "system_prompt": "旧提示词",
                "status": 1,
                "is_default": 0,
            },
            "skills": [],
            "config": {"workspace": None},
        }
        directory = _FakeDirectory({"_agent-creator": stale})
        self._run(directory)
        # _agent-creator 对齐 + _ops-assistant 首次注册
        self.assertEqual(len(directory.saved), 2)
        saved = {code: payload for code, payload, _ in directory.saved}
        self.assertIn("_agent-creator", saved)
        self.assertIn("_ops-assistant", saved)
        self.assertEqual(
            saved["_agent-creator"]["agent_name"], "智能体工厂"
        )

        self._run(directory)
        self.assertEqual(len(directory.saved), 2)
        self.assertEqual(
            directory.profiles["_agent-creator"]["agent"]["agent_name"],
            "智能体工厂",
        )
        self.assertEqual(
            directory.profiles["_ops-assistant"]["agent"]["agent_name"],
            "使用问题排障助手",
        )


if __name__ == "__main__":
    unittest.main()
