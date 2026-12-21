"""并发配置端口测试：单一真源 → 两热层 + 缓存失效 + 回填（agent/编排统一目标）。"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from bocomadp.adapters.bocomagent.concurrency import concurrency_config as cc
from bocomadp.config import PlatformSettings


class _FakeRedis:
    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, object]] = {}
        self.values: dict[str, str] = {}
        self.deleted: list[str] = []

    async def hset(self, key: str, field: str, value: object) -> None:
        self.hashes.setdefault(key, {})[field] = value

    async def delete(self, *keys: str) -> None:
        self.deleted.extend(keys)
        for key in keys:
            self.hashes.pop(key, None)

    async def set(self, key: str, value: str, ex: int = 0) -> None:
        self.values[key] = value

    async def get(self, key: str):
        return self.values.get(key)


class _FakeRepo:
    def __init__(self, records: list[dict] | None = None) -> None:
        self.records = records or []

    async def list(self, domain: str, *, filters=None):
        if not filters:
            return list(self.records)
        return [
            r for r in self.records
            if all(r.get(k) == v for k, v in filters.items())
        ]

    async def insert(self, domain: str, record: dict) -> dict:
        self.records.append(record)
        return record

    async def update(self, domain: str, record_id: str, changes: dict):
        for r in self.records:
            if r["id"] == record_id:
                r.update(changes)
                return r
        return None

    async def delete(self, domain: str, record_id: str) -> bool:
        before = len(self.records)
        self.records = [r for r in self.records if r["id"] != record_id]
        return len(self.records) < before


class _Mgr:
    def __init__(self) -> None:
        self.invalidated: list[str] = []

    def invalidate_pool_size(self, owner: str) -> None:
        self.invalidated.append(owner)


def _target_record(
    record_id: str,
    target_type: str,
    target_code: str,
    max_running: int,
    max_active_pods: int,
) -> dict:
    return {
        "id": record_id,
        "target_type": target_type,
        "target_code": target_code,
        "payload": {
            "max_running": max_running,
            "max_active_pods": max_active_pods,
        },
    }


class ConcurrencyConfigTests(unittest.TestCase):
    def test_default_target_limit_uses_real_setting(self) -> None:
        with patch.dict("os.environ", {"CHAT_CONCURRENCY_LIMIT": "7"}):
            self.assertEqual(PlatformSettings.from_env().chat_concurrency_limit, 7)
            self.assertEqual(cc.default_target_max_running(), 7)

    def test_save_writes_source_two_hot_layers_and_invalidates(self) -> None:
        import asyncio

        repo = _FakeRepo()
        redis = _FakeRedis()
        mgr = _Mgr()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.products.store.get_product_repository", return_value=repo
            ), patch(
                "bocomadp.adapters.bocomagent.workspace.workspace_k8s.get_k8s_manager",
                return_value=mgr,
            ):
                return await cc.save_concurrency(
                    "agent-1",
                    {"max_running": 3, "max_active_pods": 2},
                    operator="tester",
                )

        result = asyncio.run(run())
        self.assertEqual(result["target_type"], "agent")
        self.assertEqual(result["target_code"], "agent-1")
        self.assertEqual(result["max_running"], 3)
        self.assertEqual(result["max_active_pods"], 2)
        self.assertTrue(result["runtime_synced"])
        self.assertEqual(
            redis.hashes["agentscope:chat_concurrency:agent-1"]["max_running"], 3
        )
        self.assertEqual(
            redis.hashes["agentscope:pool:agent-1"]["max_active_pods"], 2
        )
        self.assertEqual(mgr.invalidated, ["agent-1"])
        self.assertEqual(len(repo.records), 1)
        self.assertEqual(repo.records[0]["target_type"], "agent")
        self.assertEqual(repo.records[0]["target_code"], "agent-1")
        self.assertEqual(repo.records[0]["payload"]["max_running"], 3)

    def test_save_orchestration_uses_prefixed_owner_and_keys(self) -> None:
        import asyncio

        repo = _FakeRepo()
        redis = _FakeRedis()
        mgr = _Mgr()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.products.store.get_product_repository", return_value=repo
            ), patch(
                "bocomadp.adapters.bocomagent.workspace.workspace_k8s.get_k8s_manager",
                return_value=mgr,
            ):
                return await cc.save_concurrency(
                    "INTENT.DEAL",
                    {"max_running": 2, "max_active_pods": 4},
                    operator="tester",
                    target_type="orchestration",
                )

        result = asyncio.run(run())
        self.assertEqual(result["target_type"], "orchestration")
        self.assertEqual(result["target_code"], "INTENT.DEAL")
        self.assertEqual(
            redis.hashes[
                "agentscope:chat_concurrency:orchestration:INTENT.DEAL"
            ]["max_running"],
            2,
        )
        self.assertEqual(
            redis.hashes["agentscope:pool:orchestration:INTENT.DEAL"][
                "max_active_pods"
            ],
            4,
        )
        self.assertEqual(mgr.invalidated, ["orchestration:INTENT.DEAL"])

    def test_save_merges_defaults_and_updates_existing_record(self) -> None:
        import asyncio

        repo = _FakeRepo(
            [
                _target_record("r1", "agent", "agent-1", 3, 2),
            ]
        )
        redis = _FakeRedis()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.products.store.get_product_repository", return_value=repo
            ), patch(
                "bocomadp.adapters.bocomagent.workspace.workspace_k8s.get_k8s_manager",
                return_value=None,
            ):
                return await cc.save_concurrency(
                    "agent-1",
                    {"max_running": 5},
                    operator="tester",
                )

        result = asyncio.run(run())
        self.assertEqual(len(repo.records), 1)
        self.assertEqual(result["max_running"], 5)
        # 未提供的 max_active_pods 保留现有值，而不是回退全局默认
        self.assertEqual(result["max_active_pods"], 2)

    def test_save_new_record_partial_uses_global_defaults(self) -> None:
        import asyncio

        repo = _FakeRepo()
        redis = _FakeRedis()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.products.store.get_product_repository", return_value=repo
            ), patch(
                "bocomadp.adapters.bocomagent.workspace.workspace_k8s.get_k8s_manager",
                return_value=None,
            ):
                return await cc.save_concurrency(
                    "agent-1",
                    {"max_running": 5},
                    operator="tester",
                )

        result = asyncio.run(run())
        self.assertEqual(result["max_running"], 5)
        self.assertEqual(result["max_active_pods"], cc.global_max_active_pods())

    def test_save_rejects_unknown_field(self) -> None:
        import asyncio

        async def run():
            with patch.object(cc, "_redis", return_value=None):
                with self.assertRaisesRegex(ValueError, "未知字段"):
                    await cc.save_concurrency(
                        "agent-1",
                        {"max_running": 1, "limit": 2},
                        operator="tester",
                    )

        asyncio.run(run())

    def test_save_rejects_invalid_payload(self) -> None:
        import asyncio

        async def run():
            with patch.object(cc, "_redis", return_value=None):
                with self.assertRaisesRegex(ValueError, "max_running"):
                    await cc.save_concurrency(
                        "agent-1",
                        {"max_running": -1},
                        operator="tester",
                    )

        asyncio.run(run())

    def test_get_and_list_concurrency(self) -> None:
        import asyncio

        repo = _FakeRepo(
            [
                _target_record("r1", "agent", "agent-1", 3, 2),
                _target_record("r2", "orchestration", "INTENT.A", 1, 1),
            ]
        )

        async def run():
            with patch(
                "bocomadp.products.store.get_product_repository", return_value=repo
            ):
                listed = await cc.list_concurrency()
                found = await cc.get_concurrency(
                    "INTENT.A", target_type="orchestration"
                )
                missing = await cc.get_concurrency("agent-2")
                return listed, found, missing

        listed, found, missing = asyncio.run(run())
        self.assertEqual(len(listed), 2)
        self.assertEqual(found["max_running"], 1)
        self.assertTrue(found["configured"])
        self.assertFalse(missing["configured"])
        self.assertEqual(
            missing["max_running"], cc.default_target_max_running()
        )

    def test_delete_clears_source_and_hot_layers(self) -> None:
        import asyncio

        repo = _FakeRepo(
            [
                _target_record("r1", "agent", "agent-1", 3, 2),
                _target_record("r2", "orchestration", "INTENT.A", 1, 1),
            ]
        )
        redis = _FakeRedis()
        redis.hashes["agentscope:pool:agent-1"] = {"max_active_pods": 2}

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.products.store.get_product_repository", return_value=repo
            ), patch(
                "bocomadp.adapters.bocomagent.workspace.workspace_k8s.get_k8s_manager",
                return_value=None,
            ):
                await cc.delete_concurrency("agent-1")

        asyncio.run(run())
        self.assertEqual(len(repo.records), 1)
        self.assertEqual(repo.records[0]["target_code"], "INTENT.A")
        self.assertIn("agentscope:pool:agent-1", redis.deleted)
        self.assertIn("agentscope:chat_concurrency:agent-1", redis.deleted)

    def test_release_runtime_clears_hot_layers_without_repo(self) -> None:
        import asyncio

        redis = _FakeRedis()
        redis.hashes["agentscope:chat_concurrency:agent-1"] = {"max_running": 3}
        redis.hashes["agentscope:pool:agent-1"] = {"max_active_pods": 2}
        mgr = _Mgr()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.adapters.bocomagent.workspace.workspace_k8s.get_k8s_manager",
                return_value=mgr,
            ), patch(
                "bocomadp.products.store.get_product_repository",
                side_effect=AssertionError("release_runtime 不应打开业务仓储"),
            ):
                await cc.release_runtime("agent-1")

        asyncio.run(run())
        self.assertIn("agentscope:chat_concurrency:agent-1", redis.deleted)
        self.assertIn("agentscope:pool:agent-1", redis.deleted)
        self.assertEqual(mgr.invalidated, ["agent-1"])

    def test_release_runtime_orchestration_clears_prefixed_keys(self) -> None:
        import asyncio

        redis = _FakeRedis()
        mgr = _Mgr()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.adapters.bocomagent.workspace.workspace_k8s.get_k8s_manager",
                return_value=mgr,
            ):
                await cc.release_runtime(
                    "INTENT.A", target_type="orchestration"
                )

        asyncio.run(run())
        self.assertIn(
            "agentscope:chat_concurrency:orchestration:INTENT.A", redis.deleted
        )
        self.assertIn(
            "agentscope:pool:orchestration:INTENT.A", redis.deleted
        )
        self.assertEqual(mgr.invalidated, ["orchestration:INTENT.A"])

    def test_sync_runtime_backfills_hot_layers(self) -> None:
        import asyncio

        repo = _FakeRepo(
            [
                _target_record("r1", "agent", "agent-1", 4, 2),
                _target_record("r2", "orchestration", "INTENT.A", 3, 2),
            ]
        )
        redis = _FakeRedis()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.products.store.get_product_repository", return_value=repo
            ):
                return await cc.sync_runtime()

        self.assertEqual(asyncio.run(run()), 2)
        self.assertEqual(
            redis.hashes["agentscope:chat_concurrency:agent-1"]["max_running"], 4
        )
        self.assertEqual(
            redis.hashes["agentscope:pool:agent-1"]["max_active_pods"], 2
        )
        self.assertEqual(
            redis.hashes[
                "agentscope:chat_concurrency:orchestration:INTENT.A"
            ]["max_running"],
            3,
        )
        self.assertEqual(
            redis.hashes["agentscope:pool:orchestration:INTENT.A"][
                "max_active_pods"
            ],
            2,
        )

    def test_unknown_target_type_rejected(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency.concurrency_target import (
            normalize_target,
        )

        with self.assertRaisesRegex(ValueError, "未知并发目标类型"):
            normalize_target("scene", "x")
        with self.assertRaisesRegex(ValueError, "不能为空"):
            normalize_target("agent", "  ")

    def test_save_global_limits_writes_source_and_runtime(self) -> None:
        import asyncio

        repo = _FakeRepo()
        redis = _FakeRedis()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.products.store.get_product_repository",
                return_value=repo,
            ):
                return await cc.save_global_limits(
                    {
                        "global_max_running": 8,
                        "max_running_per_user": 3,
                    },
                    operator="admin",
                )

        result = asyncio.run(run())
        self.assertEqual(result["global_max_running"], 8)
        self.assertEqual(result["max_running_per_user"], 3)
        self.assertTrue(result["runtime_synced"])
        self.assertEqual(
            redis.hashes[cc.GLOBAL_RUNTIME_KEY]["global_max_running"], 8
        )
        self.assertEqual(repo.records[0]["id"], cc.SETTINGS_ID)

    def test_business_pool_total_capacity_rejects_overflow(self) -> None:
        import asyncio

        repo = _FakeRepo([
            _target_record("r1", "agent", "agent-1", 1, 10),
        ])
        redis = _FakeRedis()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.products.store.get_product_repository",
                return_value=repo,
            ):
                await cc.save_concurrency(
                    "agent-2", {"max_active_pods": 5}, operator="admin"
                )
                with self.assertRaisesRegex(ValueError, "业务池容器总上限"):
                    await cc.save_concurrency(
                        "agent-3", {"max_active_pods": 1}, operator="admin"
                    )

        asyncio.run(run())

    def test_global_settings_include_debug_and_business_pool_fields(self) -> None:
        import asyncio

        repo = _FakeRepo()
        redis = _FakeRedis()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.products.store.get_product_repository",
                return_value=repo,
            ):
                return await cc.save_global_limits(
                    {
                        "global_max_running": 8,
                        "max_running_per_user": 3,
                        "debug_pool_max_running": 4,
                        "debug_pool_max_active_pods": 6,
                        "business_pool_max_active_pods": 15,
                    },
                    operator="admin",
                )

        result = asyncio.run(run())
        self.assertEqual(result["debug_pool_max_active_pods"], 6)
        self.assertEqual(result["business_pool_max_active_pods"], 15)
        runtime = redis.hashes[cc.GLOBAL_RUNTIME_KEY]
        self.assertEqual(runtime["debug_pool_max_running"], 4)
        self.assertEqual(runtime["debug_pool_max_active_pods"], 6)
        self.assertEqual(runtime["business_pool_max_active_pods"], 15)

    def test_per_user_limit_cannot_exceed_global(self) -> None:
        import asyncio

        repo = _FakeRepo()
        redis = _FakeRedis()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.products.store.get_product_repository",
                return_value=repo,
            ):
                return await cc.save_global_limits(
                    {
                        "global_max_running": 2,
                        "max_running_per_user": 5,
                    },
                    operator="admin",
                )

        with self.assertRaisesRegex(ValueError, "不能大于"):
            asyncio.run(run())
        self.assertEqual(repo.records, [])


if __name__ == "__main__":
    unittest.main()
