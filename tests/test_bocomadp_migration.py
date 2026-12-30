"""存量数据迁移模块单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bocomadp import build_manage_payloads, migrate_agents


class TestMigration(unittest.TestCase):
    def test_build_manage_payloads(self) -> None:
        payloads = build_manage_payloads(
            [
                {
                    "id": "agent-1",
                    "name": "测试助手",
                    "description": "描述",
                    "system_prompt": "提示词",
                    "custom_tools": ["lookup_customer"],
                    "context": {"trigger_ratio": 0.8, "reserve_ratio": 0.1},
                    "telemetry": True,
                    "react_config": {"max_iters": 5},
                    "hitl": {"enabled": True},
                }
            ]
        )
        self.assertEqual(payloads[0]["agent_code"], "agent-1")
        self.assertEqual(payloads[0]["agent_name"], "测试助手")
        self.assertEqual(payloads[0]["local_tools"], ["lookup_customer"])
        self.assertEqual(
            payloads[0]["config_json"],
            {
                "context": {"trigger_ratio": 0.8, "reserve_ratio": 0.1},
                "telemetry": True,
            },
        )
        self.assertEqual(payloads[0]["hitl"], {"enabled": True})

    def test_migrate_agents_writes_config_and_payloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            input_path = root / "agents.json"
            input_path.write_text(
                json.dumps(
                    {
                        "agents": [
                            {
                                "id": "agent-1",
                                "name": "测试助手",
                                "system_prompt": "提示词",
                            }
                        ],
                        "skills": [{"name": "skill-a"}],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            sdk_src = root / "sdk-src"
            payloads_path = root / "payloads.json"

            result = migrate_agents(input_path, sdk_src, payloads_path)

            self.assertEqual(result["agents"], 1)
            self.assertEqual(result["skills"], 1)
            self.assertTrue((sdk_src / "agent_configs" / "agents.yml").exists())
            payloads = json.loads(payloads_path.read_text(encoding="utf-8"))
            self.assertEqual(payloads[0]["agent_code"], "agent-1")


if __name__ == "__main__":
    unittest.main()
