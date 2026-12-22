"""并发配置端口测试：容器配额统一模型（真源 → 热层 → 缓存失效 → 回填）。"""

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

    async def hget(self, key: str, field: str):
        return self.hashes.get(key, {}).get(field)

    async def delete(self, *keys: str) -> None:
        self.deleted.extend(keys)
        for key in keys:
            self.hashes.pop(key, None)

    async def set(self, key: str, value: str, ex: int = 0) -> None:
        self.values[key] = value

    async def get(self, key: str):
        return self.values.get(key)


class _FakeRepo:
    def __init__(
        self,
        records: list[dict] | None = None,
        *,
        settings: dict | None = None,
    ) -> None:
        # 默认记录落在场景域；域隔离是真实仓储语义，避免 settings 混入配额统计。
        self._buckets: dict[str, list[dict]] = {
            cc.DOMAIN: list(records or []),
            cc.SETTINGS_DOMAIN: [settings] if settings else [],
        }

    @property
    def records(self) -> list[dict]:
        return self._buckets[cc.DOMAIN]

    async def list(self, domain: str, *, filters=None):
        bucket = self._buckets.setdefault(domain, [])
        if not filters:
            return list(bucket)
        return [
            r for r in bucket
            if all(r.get(k) == v for k, v in filters.items())
        ]

    async def insert(self, domain: str, record: dict) -> dict:
        self._buckets.setdefault(domain, []).append(record)
        return record

    async def update(self, domain: str, record_id: str, changes: dict):
        for r in self._buckets.setdefault(domain, []):
            if r["id"] == record_id:
                r.update(changes)
                return r
        return None

    async def delete(self, domain: str, record_id: str) -> bool:
        bucket = self._buckets.setdefault(domain, [])
        before = len(bucket)
        self._buckets[domain] = [r for r in bucket if r["id"] != record_id]
        return len(self._buckets[domain]) < before


class _Mgr:
    def __init__(self) -> None:
        self.invalidated: list[str] = []
        self.invalidated_all = 0

    def invalidate_pool_size(self, owner: str) -> None:
        self.invalidated.append(owner)

    def invalidate_all_pool_sizes(self) -> None:
        self.invalidated_all += 1


def _target_record(
    record_id: str,
    target_type: str,
    target_code: str,
    containers: int,
) -> dict:
    return {
        "id": record_id,
        "target_type": target_type,
        "target_code": target_code,
        "payload": {"containers": containers},
    }


def _settings_record(**fields) -> dict:
    return {"id": cc.SETTINGS_ID, "payload": dict(fields)}


class ConcurrencyConfigTests(unittest.TestCase):
    def test_default_scene_containers_is_one(self) -> None:
        self.assertEqual(cc.default_scene_containers(), 1)

    def test_env_defaults_by_environment(self) -> None:
        with patch.dict("os.environ", {"ENV": "sit"}, clear=False):
            os_env = {k: v for k, v in __import__("os").environ.items()
                      if not k.startswith(("ADP_MAX_CONTAINERS", "ADP_DEBUG_POOL_CONTAINERS"))}
            with patch.dict("os.environ", os_env, clear=True):
                settings = PlatformSettings.from_env()
                self.assertEqual(settings.max_containers, 10)
                self.assertEqual(settings.debug_containers, 8)
        with patch.dict("os.environ", {"ENV": "prd"}, clear=False):
            os_env = {k: v for k, v in __import__("os").environ.items()
                      if not k.startswith(("ADP_MAX_CONTAINERS", "ADP_DEBUG_POOL_CONTAINERS"))}
            with patch.dict("os.environ", os_env, clear=True):
                settings = PlatformSettings.from_env()
                self.assertEqual(settings.max_containers, 80)
                self.assertEqual(settings.debug_containers, 2)

    def test_save_writes_source_pool_hot_layer_and_invalidates(self) -> None:
        import asyncio

        repo = _FakeRepo(settings=_settings_record(debug_containers=2))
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
                    "agent-1", {"containers": 3}, operator="tester"
                )

        result = asyncio.run(run())
        self.assertEqual(result["target_type"], "agent")
        self.assertEqual(result["target_code"], "agent-1")
        self.assertEqual(result["containers"], 3)
        self.assertTrue(result["runtime_synced"])
        self.assertEqual(
            redis.hashes["agentscope:pool:agent-1"]["containers"], 3
        )
        self.assertEqual(mgr.invalidated, ["agent-1"])
        self.assertEqual(len(repo.records), 1)
        self.assertEqual(repo.records[0]["payload"]["containers"], 3)

    def test_save_orchestration_uses_prefixed_owner_and_key(self) -> None:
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
                    {"containers": 2},
                    operator="tester",
                    target_type="orchestration",
                )

        result = asyncio.run(run())
        self.assertEqual(result["target_type"], "orchestration")
        self.assertEqual(
            redis.hashes["agentscope:pool:orchestration:INTENT.DEAL"][
                "containers"
            ],
            2,
        )
        self.assertEqual(mgr.invalidated, ["orchestration:INTENT.DEAL"])

    def test_save_merges_defaults_and_updates_existing_record(self) -> None:
        import asyncio

        repo = _FakeRepo([_target_record("r1", "agent", "agent-1", 2)])
        redis = _FakeRedis()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.products.store.get_product_repository", return_value=repo
            ), patch(
                "bocomadp.adapters.bocomagent.workspace.workspace_k8s.get_k8s_manager",
                return_value=None,
            ):
                return await cc.save_concurrency(
                    "agent-1", {}, operator="tester"
                )

        result = asyncio.run(run())
        self.assertEqual(len(repo.records), 1)
        # 空更新保留现有值
        self.assertEqual(result["containers"], 2)

    def test_save_rejects_unknown_field(self) -> None:
        import asyncio

        async def run():
            with patch.object(cc, "_redis", return_value=None):
                with self.assertRaisesRegex(ValueError, "未知字段"):
                    await cc.save_concurrency(
                        "agent-1", {"containers": 1, "max_running": 2},
                        operator="tester",
                    )

        asyncio.run(run())

    def test_save_rejects_invalid_payload(self) -> None:
        import asyncio

        async def run():
            with patch.object(cc, "_redis", return_value=None):
                with self.assertRaisesRegex(ValueError, "containers"):
                    await cc.save_concurrency(
                        "agent-1", {"containers": -1}, operator="tester"
                    )

        asyncio.run(run())

    def test_get_and_list_concurrency(self) -> None:
        import asyncio

        repo = _FakeRepo([
            _target_record("r1", "agent", "agent-1", 3),
            _target_record("r2", "orchestration", "INTENT.A", 1),
        ])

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
        self.assertEqual(found["containers"], 1)
        self.assertTrue(found["configured"])
        self.assertFalse(missing["configured"])
        self.assertEqual(
            missing["containers"], cc.default_scene_containers()
        )

    def test_delete_clears_source_and_pool_hot_layer(self) -> None:
        import asyncio

        repo = _FakeRepo([
            _target_record("r1", "agent", "agent-1", 3),
            _target_record("r2", "orchestration", "INTENT.A", 1),
        ])
        redis = _FakeRedis()
        redis.hashes["agentscope:pool:agent-1"] = {"containers": 3}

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

    def test_release_runtime_clears_pool_hot_layer_without_repo(self) -> None:
        import asyncio

        redis = _FakeRedis()
        redis.hashes["agentscope:pool:agent-1"] = {"containers": 3}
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
        self.assertIn("agentscope:pool:agent-1", redis.deleted)
        self.assertEqual(mgr.invalidated, ["agent-1"])

    def test_sync_runtime_backfills_pool_hot_layers(self) -> None:
        import asyncio

        repo = _FakeRepo([
            _target_record("r1", "agent", "agent-1", 4),
            _target_record("r2", "orchestration", "INTENT.A", 3),
        ])
        redis = _FakeRedis()

        async def run():
            with patch.object(cc, "_redis", return_value=redis), patch(
                "bocomadp.products.store.get_product_repository", return_value=repo
            ):
                return await cc.sync_runtime()

        self.assertEqual(asyncio.run(run()), 2)
        self.assertEqual(
            redis.hashes["agentscope:pool:agent-1"]["containers"], 4
        )
        self.assertEqual(
            redis.hashes["agentscope:pool:orchestration:INTENT.A"][
                "containers"
            ],
            3,
        )

    def test_unknown_target_type_rejected(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency.concurrency_target import (
            normalize_target,
        )

        with self.assertRaisesRegex(ValueError, "未知并发目标类型"):
            normalize_target("scene", "x")
        with self.assertRaisesRegex(ValueError, "不能为空"):
            normalize_target("agent", "  ")

    def test_global_settings_writes_editable_fields(self) -> None:
        import asyncio
        import os

        repo = _FakeRepo()
        redis = _FakeRedis()

        async def run():
            with patch.dict(os.environ, {"ADP_MAX_CONTAINERS": "80"}, clear=False):
                with patch.object(cc, "_redis", return_value=redis), patch(
                    "bocomadp.products.store.get_product_repository",
                    return_value=repo,
                ):
                    result = await cc.save_global_limits(
                        {
                            "debug_containers": 4,
                            "per_user_sessions": 3,
                        },
                        operator="admin",
                    )
                    listed = await cc.get_global_limits()
                    return result, listed

        result, listed = asyncio.run(run())
        self.assertEqual(result["max_containers"], 80)
        self.assertEqual(result["debug_containers"], 4)
        self.assertEqual(result["per_user_sessions"], 3)
        self.assertTrue(result["runtime_synced"])
        self.assertEqual(listed["max_containers"], 80)
        self.assertEqual(listed["debug_containers"], 4)
        runtime = redis.hashes[cc.GLOBAL_RUNTIME_KEY]
        self.assertEqual(runtime["max_containers"], 80)
        self.assertEqual(runtime["debug_containers"], 4)
        self.assertEqual(runtime["per_user_sessions"], 3)
        stored = repo._buckets[cc.SETTINGS_DOMAIN][0]["payload"]
        self.assertNotIn("max_containers", stored)

    def test_global_settings_rejects_max_containers(self) -> None:
        import asyncio
        import os

        repo = _FakeRepo()
        redis = _FakeRedis()

        async def run():
            with patch.dict(os.environ, {"ADP_MAX_CONTAINERS": "80"}, clear=False):
                with patch.object(cc, "_redis", return_value=redis), patch(
                    "bocomadp.products.store.get_product_repository",
                    return_value=repo,
                ):
                    await cc.save_global_limits(
                        {"max_containers": 20}, operator="admin"
                    )

        with self.assertRaisesRegex(ValueError, "不可通过平台修改"):
            asyncio.run(run())
        self.assertEqual(repo._buckets[cc.SETTINGS_DOMAIN], [])

    def test_global_settings_ignores_stored_max_containers(self) -> None:
        import asyncio
        import os

        repo = _FakeRepo(
            settings=_settings_record(max_containers=999, debug_containers=2)
        )

        async def run():
            with patch.dict(os.environ, {"ADP_MAX_CONTAINERS": "80"}, clear=False):
                with patch(
                    "bocomadp.products.store.get_product_repository",
                    return_value=repo,
                ):
                    return await cc.get_global_limits()

        limits = asyncio.run(run())
        self.assertEqual(limits["max_containers"], 80)
        self.assertEqual(limits["debug_containers"], 2)

    def test_debug_cannot_exceed_total(self) -> None:
        import asyncio
        import os

        repo = _FakeRepo()
        redis = _FakeRedis()

        async def run():
            with patch.dict(os.environ, {"ADP_MAX_CONTAINERS": "2"}, clear=False):
                with patch.object(cc, "_redis", return_value=redis), patch(
                    "bocomadp.products.store.get_product_repository",
                    return_value=repo,
                ):
                    return await cc.save_global_limits(
                        {"debug_containers": 5},
                        operator="admin",
                    )

        with self.assertRaisesRegex(ValueError, "不能大于容器总上限"):
            asyncio.run(run())
        self.assertEqual(repo.records, [])

    def test_debug_cannot_exceed_budget_with_allocated(self) -> None:
        import asyncio
        import os

        repo = _FakeRepo(
            [
                _target_record("r1", "agent", "agent-1", 10),
                _target_record("r2", "orchestration", "INTENT.A", 8),
            ],
            settings=_settings_record(debug_containers=2),
        )
        redis = _FakeRedis()

        async def run():
            with patch.dict(os.environ, {"ADP_MAX_CONTAINERS": "20"}, clear=False):
                with patch.object(cc, "_redis", return_value=redis), patch(
                    "bocomadp.products.store.get_product_repository",
                    return_value=repo,
                ):
                    return await cc.save_global_limits(
                        {"debug_containers": 3}, operator="admin"
                    )

        # debug 3 + allocated 18 = 21 > 20
        with self.assertRaisesRegex(ValueError, "至少需要 21"):
            asyncio.run(run())

    def test_container_budget_rejects_new_scene(self) -> None:
        import asyncio
        import os

        repo = _FakeRepo(
            [
                _target_record("r1", "agent", "agent-1", 10),
                _target_record("r2", "agent", "agent-2", 6),
            ],
            settings=_settings_record(debug_containers=2),
        )

        async def run():
            with patch.dict(os.environ, {"ADP_MAX_CONTAINERS": "20"}, clear=False):
                with patch(
                    "bocomadp.products.store.get_product_repository",
                    return_value=repo,
                ):
                    # 已分配 16，空闲 = 20-2-16 = 2；申请 5 应拒绝
                    with self.assertRaisesRegex(ValueError, "超出剩余容量"):
                        await cc.check_container_budget("agent", "agent-3", 5)
                    # 申请 2 通过
                    await cc.check_container_budget("agent", "agent-3", 2)

        asyncio.run(run())

    def test_container_budget_excludes_self_on_update(self) -> None:
        import asyncio
        import os

        repo = _FakeRepo(
            [_target_record("r1", "agent", "agent-1", 10)],
            settings=_settings_record(debug_containers=2),
        )

        async def run():
            with patch.dict(os.environ, {"ADP_MAX_CONTAINERS": "20"}, clear=False):
                with patch(
                    "bocomadp.products.store.get_product_repository",
                    return_value=repo,
                ):
                    # 更新 agent-1 自身：排除自身 10，空闲 = 20-2 = 18，申请 12 通过
                    await cc.check_container_budget("agent", "agent-1", 12)

        asyncio.run(run())

    def test_scene_containers_debug_reads_runtime_global_limit(self) -> None:
        import asyncio

        redis = _FakeRedis()
        redis.hashes["agentscope:chat_concurrency:global"] = {
            "debug_containers": 7
        }

        async def run():
            with patch.object(cc, "_redis", return_value=redis):
                return await cc.scene_containers("debug")

        self.assertEqual(asyncio.run(run()), 7)

    def test_scene_containers_reads_pool_hot_layer(self) -> None:
        import asyncio

        redis = _FakeRedis()
        redis.hashes["agentscope:pool:agent-1"] = {"containers": 9}

        async def run():
            with patch.object(cc, "_redis", return_value=redis):
                return await cc.scene_containers("agent-1")

        self.assertEqual(asyncio.run(run()), 9)

    def test_scene_containers_falls_back_to_default(self) -> None:
        import asyncio

        async def run():
            with patch.object(cc, "_redis", return_value=_FakeRedis()):
                return await cc.scene_containers("agent-missing")

        self.assertEqual(asyncio.run(run()), 1)


if __name__ == "__main__":
    unittest.main()
