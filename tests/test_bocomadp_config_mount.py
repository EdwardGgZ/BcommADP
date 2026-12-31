"""配置挂载层单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bocomadp import (
    ConfigMountPlan,
    install_config,
    plan_from_agents,
    render_agents,
)


def _load_rendered(text: str) -> dict:
    body = "\n".join(
        line for line in text.splitlines() if not line.startswith("#")
    )
    return json.loads(body)


class TestConfigMount(unittest.TestCase):
    def test_plan_from_agents_maps_sdk_fields(self) -> None:
        plan = plan_from_agents(
            [
                {
                    "agent_code": "agent-1",
                    "name": "测试助手",
                    "description": "描述",
                    "system_prompt": "提示词",
                    "skills": ["skill-a"],
                    "mcp_tools": ["mcp-a"],
                    "local_tools": ["lookup_customer"],
                    "config_json": {
                        "memory": {"injection_enabled": True, "extraction_enabled": False},
                        "knowledge": {"enabled": True, "space_codes": ["SP1"]},
                        "telemetry": True,
                    },
                }
            ],
            [{"name": "skill-a", "skill_dir": "skill-a"}],
        )

        agent = plan.agents[0]
        self.assertEqual(agent["name"], "agent-1")
        self.assertEqual(agent["description"], "描述")
        self.assertEqual(agent["system_prompt"], "提示词")
        self.assertEqual(agent["skills"], ["skill-a"])
        self.assertEqual(agent["mcp_tools"], ["mcp-a"])
        self.assertEqual(agent["custom_tools"], ["lookup_customer"])
        self.assertEqual(
            agent["memory"],
            {"injection_enabled": True, "extraction_enabled": False},
        )
        self.assertEqual(
            agent["knowledge"], {"enabled": True, "space_codes": ["SP1"]}
        )
        self.assertTrue(agent["telemetry"])
        self.assertNotIn("config_json", agent)
        self.assertEqual(plan.skills[0]["name"], "skill-a")

    def test_render_agents_uses_sdk_envelope(self) -> None:
        plan = ConfigMountPlan(
            agents=[{"name": "agent-1", "system_prompt": "提示词"}]
        )
        data = _load_rendered(render_agents(plan))
        self.assertEqual(data["agentscope"]["config"]["agents"][0]["name"], "agent-1")

    def test_install_config_writes_sdk_files(self) -> None:
        plan = ConfigMountPlan(
            agents=[{"name": "agent-1"}],
            skills=[{"name": "skill-a"}],
            exposed_agents=[{"name": "agent-1"}],
            env_overrides={"CONFIG_SOURCE": "database"},
        )

        with tempfile.TemporaryDirectory() as tmp:
            sdk_src = Path(tmp) / "src"
            written = install_config(plan, sdk_src)

            names = {path.name for path in written}
            self.assertEqual(
                names,
                {
                    "agents.yml",
                    "skills.yml",
                    "middlewares.yml",
                    "remote_expose.yml",
                    ".env.bocomadp",
                },
            )

            agents = _load_rendered(
                (sdk_src / "agent_configs" / "agents.yml").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(
                agents["agentscope"]["config"]["agents"][0]["name"],
                "agent-1",
            )

            env_text = (
                sdk_src / "micro_config" / ".env.bocomadp"
            ).read_text(encoding="utf-8")
            self.assertIn("CONFIG_SOURCE=database", env_text)

    def test_install_config_is_idempotent(self) -> None:
        plan = ConfigMountPlan(agents=[{"name": "agent-1"}])

        with tempfile.TemporaryDirectory() as tmp:
            sdk_src = Path(tmp) / "src"
            install_config(plan, sdk_src)
            install_config(plan, sdk_src)

            path = sdk_src / "agent_configs" / "agents.yml"
            self.assertFalse(path.with_suffix(".yml.tmp").exists())
            self.assertIn("agent-1", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
