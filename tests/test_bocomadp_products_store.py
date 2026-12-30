"""平台产品仓储 payload 扁平化与结构迁移测试。"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from bocomadp.products import store
from bocomadp.storage import mysql as storage_mysql


class StorePayloadTests(unittest.TestCase):
    def test_payload_flattens_explicit_payload_dict(self) -> None:
        record = {
            "id": "r1",
            "user_id": "alice",
            "target_type": "agent",
            "target_code": "agent-1",
            "payload": {"max_running": 3},
            "extra": "kept",
        }
        payload = store._payload(record)
        self.assertEqual(payload["max_running"], 3)
        self.assertEqual(payload["extra"], "kept")
        self.assertNotIn("payload", payload)
        self.assertNotIn("id", payload)
        self.assertNotIn("target_code", payload)

    def test_from_row_merges_flat_payload(self) -> None:
        row = {
            "id": "r1",
            "user_id": "alice",
            "target_type": "agent",
            "target_code": "agent-1",
            "payload": json.dumps({"max_running": 3}),
        }
        data = store._from_row(row)
        self.assertEqual(data["max_running"], 3)
        self.assertEqual(data["payload"], {"max_running": 3})

    def test_from_row_unwraps_legacy_nested_payload(self) -> None:
        row = {
            "id": "r1",
            "user_id": "alice",
            "payload": {"payload": {"max_running": 3}},
        }
        data = store._from_row(row)
        self.assertEqual(data["max_running"], 3)
        self.assertEqual(data["payload"], {"max_running": 3})


class PlatformSchemaTests(unittest.TestCase):
    def test_baseline_sql_covers_all_platform_tables(self) -> None:
        baseline = (
            Path(__file__).resolve().parents[1]
            / "deploy"
            / "oceanbase"
            / "init"
            / "03-bocomadp-platform.sql"
        )
        text = baseline.read_text(encoding="utf-8")
        names = set(
            re.findall(
                r"CREATE TABLE IF NOT EXISTS\s+`?([A-Za-z0-9_]+)", text
            )
        )
        expected = set(store.TABLES.values()) | set(
            storage_mysql.EXPECTED_TABLES
        )
        self.assertIn("USE bocomadp;", text)
        self.assertEqual(len(expected), 30)
        self.assertEqual(names, expected)

    def test_session_targets_schema_registered(self) -> None:
        self.assertEqual(
            store.TABLES["session_targets"], "platform_session_targets"
        )
        self.assertIn("session_id", store._COLUMNS["session_targets"])

    def test_validation_error_points_to_platform_baseline(self) -> None:
        error = storage_mysql.table_validation_error(["platform_missing"])
        self.assertIn("03-bocomadp-platform.sql", str(error))
        self.assertIn("platform_missing", str(error))


if __name__ == "__main__":
    unittest.main()
