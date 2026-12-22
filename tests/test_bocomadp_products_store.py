"""平台产品仓储 payload 扁平化与结构迁移测试。"""

from __future__ import annotations

import asyncio
import json
import unittest

from bocomadp.products import migrations, store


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


class _FakeResult:
    def __init__(self, rows: list[tuple]) -> None:
        self._rows = rows

    def __iter__(self):
        return iter(self._rows)


class _FakeConn:
    def __init__(self, columns, indexes) -> None:
        self.columns = columns
        self.indexes = indexes
        self.executed: list[str] = []

    async def execute(self, clause):
        sql = str(clause)
        self.executed.append(sql)
        if sql.startswith("SHOW COLUMNS"):
            return _FakeResult([(c,) for c in self.columns])
        if sql.startswith("SELECT INDEX_NAME"):
            return _FakeResult([(i,) for i in self.indexes])
        return _FakeResult([])


class StoreMigrationTests(unittest.TestCase):
    def test_migrates_legacy_agent_code_schema(self) -> None:
        conn = _FakeConn(
            columns={"id", "user_id", "agent_code", "created_at", "updated_at", "payload"},
            indexes={"PRIMARY", "uq_pcl_agent"},
        )
        asyncio.run(
            migrations.migrate_concurrency_targets(conn)
        )
        joined = "\n".join(conn.executed)
        self.assertIn("ADD COLUMN target_type", joined)
        self.assertIn("ADD COLUMN target_code", joined)
        self.assertIn("UPDATE platform_concurrency_limits", joined)
        self.assertIn("ADD UNIQUE KEY uq_pcl_target", joined)
        self.assertIn("DROP INDEX uq_pcl_agent", joined)
        self.assertIn("DROP COLUMN agent_code", joined)

    def test_new_schema_is_noop(self) -> None:
        conn = _FakeConn(
            columns={
                "id", "user_id", "target_type", "target_code",
                "created_at", "updated_at", "payload",
            },
            indexes={"PRIMARY", "uq_pcl_target"},
        )
        asyncio.run(
            migrations.migrate_concurrency_targets(conn)
        )
        self.assertEqual(len(conn.executed), 1)

    def test_scene_code_columns_added_to_both_tables(self) -> None:
        conn = _FakeConn(
            columns={"id", "user_id", "intent_type", "target_type", "target_code", "payload"},
            indexes=set(),
        )
        asyncio.run(migrations.migrate_scene_code(conn))
        joined = "\n".join(conn.executed)
        self.assertIn(
            "ALTER TABLE platform_orchestration_owners ADD COLUMN scene_code", joined
        )
        self.assertIn(
            "ALTER TABLE platform_concurrency_limits ADD COLUMN scene_code", joined
        )

    def test_scene_code_columns_idempotent_when_present(self) -> None:
        conn = _FakeConn(
            columns={"id", "scene_code", "payload"},
            indexes=set(),
        )
        asyncio.run(migrations.migrate_scene_code(conn))
        # 一次 SHOW COLUMNS/表，无 ALTER
        self.assertEqual(len(conn.executed), 2)
        self.assertTrue(all("ALTER" not in sql for sql in conn.executed))

    def test_session_targets_schema_registered(self) -> None:
        self.assertEqual(
            store.TABLES["session_targets"], "platform_session_targets"
        )
        self.assertIn("session_id", store._COLUMNS["session_targets"])
        self.assertIn("platform_session_targets", store._DDL)


if __name__ == "__main__":
    unittest.main()
