"""平台内置智能体注册与对齐测试（不依赖真实 SDK）。"""

from __future__ import annotations

import asyncio
import os
import unittest
from typing import Any
from unittest.mock import patch

from bocomadp.products import builtin_agents


class _FakeDirectory:
    def __init__(self, profile: dict[str, Any] | None = None) -> None:
        self.profile = profile
        self.saved: list[tuple[str, dict[str, Any], str]] = []

    async def get_profile(self, agent_code: str) -> dict[str, Any] | None:
        return self.profile

    async def save_profile(
        self,
        agent_code: str,
        payload: dict[str, Any],
        *,
        operator: str = "bocomadp",
    ) -> None:
        self.saved.append((agent_code, dict(payload), operator))
        self.profile = {
            "agent": {key: payload[key] for key in payload if key not in ("skills", "config")},
            "skills": [{"skill_code": code} for code in payload.get("skills", [])],
            "config": payload.get("config", {}),
        }


class BuiltinAgentAlignmentTests(unittest.TestCase):
    def _run(self, directory: _FakeDirectory, env: dict[str, str] | None = None) -> None:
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

    def test_registers_with_skills_and_workspace(self) -> None:
        directory = _FakeDirectory()
        self._run(directory, {"WORKSPACE_BACKEND": "opentrek_http"})

        self.assertEqual(len(directory.saved), 1)
        code, payload, operator = directory.saved[0]
        self.assertEqual(code, "_agent-creator")
        self.assertEqual(operator, "bocomadp")
        self.assertEqual(payload["skills"], list(builtin_agents.DEFAULT_SKILL_CODES))
        self.assertEqual(
            payload["config"]["workspace"],
            {"enabled": True, "backend": "opentrek_http", "isolation": "session"},
        )

    def test_production_registers_guide_assistant(self) -> None:
        directory = _FakeDirectory()
        self._run(directory, {"ENV": "prd"})

        self.assertEqual(len(directory.saved), 1)
        code, payload, operator = directory.saved[0]
        self.assertEqual(code, "_agent-creator")
        self.assertEqual(payload["agent_name"], "流程介绍助手")
        self.assertEqual(payload["skills"], [])
        self.assertIsNone(payload["config"]["workspace"])
        self.assertIn("测试环境", payload["system_prompt"])

        self._run(directory, {"ENV": "prd"})
        self.assertEqual(len(directory.saved), 1)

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
        directory = _FakeDirectory(stale)
        self._run(directory)
        self.assertEqual(len(directory.saved), 1)

        self._run(directory)
        self.assertEqual(len(directory.saved), 1)


if __name__ == "__main__":
    unittest.main()
