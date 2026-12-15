"""记忆策略适配测试：验证平台 JSON 与 SDK 1.3.1 策略模型的边界。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from types import ModuleType
from typing import Any
from unittest.mock import patch

from bocomadp.adapters.bocomagent.memory import BocomAgentMemoryPolicy


class _FakePolicy:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def model_dump(self) -> dict[str, Any]:
        return dict(self.data)


def _install_fake_sdk(
    store: dict[str, Any], calls: dict[str, Any]
) -> dict[str, ModuleType]:
    agent_spec = ModuleType("bocomagent.config_runtime.spec.agent_spec")

    def parse_memory_policy(
        raw: dict[str, Any], agent_code: str = ""
    ) -> _FakePolicy:
        calls.setdefault("parse", []).append((agent_code, dict(raw)))
        return _FakePolicy(dict(raw))

    agent_spec.parse_memory_policy = parse_memory_policy  # type: ignore[attr-defined]

    spec = ModuleType("bocomagent.config_runtime.spec")
    spec.agent_spec = agent_spec  # type: ignore[attr-defined]

    config_runtime = ModuleType("bocomagent.config_runtime")
    config_runtime.spec = spec  # type: ignore[attr-defined]

    config_store = ModuleType("bocomagent.memory.config_store")
    config_store.get_policy = lambda agent_code: store.get(agent_code)  # type: ignore[attr-defined]
    config_store.list_policies = lambda: dict(store)  # type: ignore[attr-defined]

    def replace_policies(policies: dict[str, Any]) -> None:
        calls["replace"] = policies

    config_store.replace_policies = replace_policies  # type: ignore[attr-defined]

    async def refresh_memory_policies(policies: dict[str, Any]) -> None:
        calls["refresh"] = policies

    memory = ModuleType("bocomagent.memory")
    memory.config_store = config_store  # type: ignore[attr-defined]
    memory.refresh_memory_policies = refresh_memory_policies  # type: ignore[attr-defined]

    bocomagent = ModuleType("bocomagent")
    bocomagent.memory = memory  # type: ignore[attr-defined]
    bocomagent.config_runtime = config_runtime  # type: ignore[attr-defined]

    return {
        "bocomagent": bocomagent,
        "bocomagent.memory": memory,
        "bocomagent.memory.config_store": config_store,
        "bocomagent.config_runtime": config_runtime,
        "bocomagent.config_runtime.spec": spec,
        "bocomagent.config_runtime.spec.agent_spec": agent_spec,
    }


class TestMemoryAdapter(unittest.TestCase):
    def test_replace_filters_display_fields_and_hot_reloads(self) -> None:
        store: dict[str, Any] = {}
        calls: dict[str, Any] = {}
        payload = {
            "injection_enabled": True,
            "extraction_enabled": False,
            "update_rounds": 3,
            "memory_prompt": "p",
            "top_k": 4,
            "agentName": "展示字段",
        }

        with patch.dict(sys.modules, _install_fake_sdk(store, calls)):
            asyncio.run(BocomAgentMemoryPolicy().replace({"agent-1": payload}))

        self.assertEqual(
            calls["parse"],
            [
                (
                    "agent-1",
                    {
                        "injection_enabled": True,
                        "extraction_enabled": False,
                        "update_rounds": 3,
                        "memory_prompt": "p",
                        "top_k": 4,
                    },
                )
            ],
        )
        self.assertEqual(calls["replace"], calls["refresh"])
        self.assertTrue(calls["replace"]["agent-1"].data["injection_enabled"])

    def test_get_and_list_return_plain_dicts(self) -> None:
        store: dict[str, Any] = {
            "agent-1": _FakePolicy(
                {"injection_enabled": True, "extraction_enabled": False}
            )
        }
        calls: dict[str, Any] = {}
        adapter = BocomAgentMemoryPolicy()

        with patch.dict(sys.modules, _install_fake_sdk(store, calls)):
            self.assertEqual(
                adapter.get("agent-1"),
                {"injection_enabled": True, "extraction_enabled": False},
            )
            self.assertEqual(
                adapter.list(),
                {
                    "agent-1": {
                        "injection_enabled": True,
                        "extraction_enabled": False,
                    }
                },
            )
            self.assertIsNone(adapter.get("missing"))


if __name__ == "__main__":
    unittest.main()
