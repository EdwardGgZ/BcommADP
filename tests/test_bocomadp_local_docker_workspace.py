"""本地 Docker 池后端测试（fake docker client，不依赖真实 daemon）。"""

from __future__ import annotations

import asyncio
import os
import posixpath
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from bocomadp.adapters.bocomagent.workspace import local_docker_workspace as ld
from bocomadp.adapters.bocomagent.workspace import workspace_k8s as wk
from bocomadp.adapters.bocomagent.workspace.workspace_pool import physical_owner_key


class _FakeContainer:
    def __init__(self, client, name, config) -> None:
        self._client = client
        self._name = name
        self._config = config
        self.attrs = {
            "Name": f"/{name}",
            "Config": {"Labels": dict(config.get("Labels") or {})},
            "State": {"Running": False},
        }

    async def show(self):
        return self.attrs

    async def start(self):
        self.attrs["State"]["Running"] = True

    async def delete(self, force: bool = False):
        self.attrs["State"]["Running"] = False
        self._client.containers_map.pop(self._name, None)


class _FakeContainers:
    def __init__(self) -> None:
        self.containers_map: dict[str, _FakeContainer] = {}

    def _match(self, container, filters):
        if isinstance(filters, str):
            import json
            filters = json.loads(filters)
        labels = (filters or {}).get("label") or []
        cl = container.attrs["Config"]["Labels"]
        for item in labels:
            if "=" in item:
                key, value = item.split("=", 1)
                if cl.get(key) != value:
                    return False
            elif item not in cl:
                return False
        return True

    async def get(self, name: str):
        container = self.containers_map.get(name)
        if container is None:
            raise RuntimeError("404 not found")
        return container

    async def create(self, config, *, name: str | None = None):
        if name in self.containers_map:
            raise RuntimeError("409 conflict")
        container = _FakeContainer(self, name, config)
        self.containers_map[name] = container
        return container

    async def list(self, **kwargs):
        filters = kwargs.get("filters")
        return [
            c for c in self.containers_map.values()
            if self._match(c, filters)
        ]


class _FakeVolumes:
    def __init__(self) -> None:
        self.removed: list[str] = []

    async def remove(self, name: str) -> None:
        self.removed.append(name)


class _FakeDocker:
    def __init__(self) -> None:
        self.containers = _FakeContainers()
        self.volumes = _FakeVolumes()
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class _FakeWorkspace:
    def __init__(self, **kwargs) -> None:
        self.__dict__.update(kwargs)
        self.workdir = f"/workspace/sessions/{kwargs['session_id']}"
        self.initialized = False
        self.closed = False
        self.refresh_heartbeat_interval = 0.0
        self._run_active = False
        self._container_name = kwargs.get("container_name", "")
        self._pool_hash = kwargs.get("pool_hash", "")
        self._on_demand = bool(kwargs.get("on_demand", False))
        if self._on_demand:
            self.refresh_heartbeat_interval = 0.0
        else:
            self.refresh_heartbeat_interval = kwargs.get(
                "refresh_heartbeat_interval", 0.0
            )

    async def initialize(self) -> None:
        self.initialized = True

    async def close(self) -> None:
        self.closed = True


class _TestManager(ld.LocalDockerPoolManager):
    def _new_workspace(self, **kwargs):
        return _FakeWorkspace(**kwargs)


def _manager(pool_size: int = 2, *, docker=None, scope: str = "bocomadp"):
    docker = docker or _FakeDocker()
    manager = _TestManager(
        docker_client=docker,
        image="test-workspace:local",
        max_active_pods=pool_size,
        pool_idle_ttl=7200,
        scope=scope,
    )

    async def fake_pool_size(owner: str) -> int:
        return pool_size

    manager._get_pool_size = fake_pool_size  # type: ignore[method-assign]
    return manager, docker


class LocalDockerManagerTests(unittest.TestCase):
    def test_get_workspace_creates_pool_containers_and_caches(self) -> None:
        manager, docker = _manager(pool_size=2)

        async def run():
            ws1 = await manager.get_workspace("alice", "agent-1", "s1", "w1")
            ws1_again = await manager.get_workspace("alice", "agent-1", "s1", "w1")
            ws2 = await manager.get_workspace("alice", "agent-1", "s2", "w2")
            return ws1, ws1_again, ws2

        ws1, ws1_again, ws2 = asyncio.run(run())
        self.assertIs(ws1, ws1_again)
        self.assertIsNot(ws1, ws2)
        self.assertTrue(ws1.initialized)
        self.assertEqual(len(docker.containers.containers_map), 2)
        pool_hash = manager._pool_hash(physical_owner_key("alice", "agent-1"))
        expected_names = {f"as-ws-{pool_hash}-0", f"as-ws-{pool_hash}-1"}
        self.assertTrue(expected_names.issubset(docker.containers.containers_map))
        self.assertIn(ws1._container_name, expected_names)
        self.assertIn(ws2._container_name, expected_names)
        container = docker.containers.containers_map[ws1._container_name]
        binds = container._config["HostConfig"]["Binds"]
        self.assertEqual(
            binds, [f"as-ws-vol-{pool_hash}:/workspace"]
        )
        self.assertEqual(
            container._config["Labels"][ld.AGENT_ID_LABEL], "agent-1"
        )

    def test_slot_binding_uses_stable_container_and_bind_mount(self) -> None:
        manager, docker = _manager(pool_size=2)

        async def run():
            a = await manager.get_workspace(
                "alice", "agent-1", "s1", "w1",
                physical_owner="session-slot:0", workspace_root="/slots/slot-0",
            )
            b = await manager.get_workspace(
                "bob", "agent-1", "s2", "w2",
                physical_owner="session-slot:0", workspace_root="/slots/slot-0",
            )
            return a, b

        a, b = asyncio.run(run())
        # 同一槽位跨用户命中同一容器，不受池大小影响
        self.assertEqual(a._container_name, b._container_name)
        self.assertEqual(a._container_name, "as-ws-slot-0")
        self.assertEqual(len(docker.containers.containers_map), 1)
        container = docker.containers.containers_map[a._container_name]
        self.assertEqual(
            container._config["HostConfig"]["Binds"],
            ["/slots/slot-0:/workspace"],
        )
        self.assertFalse(container._config["Labels"][ld.VOLUME_LABEL])

    def test_cache_rejects_stale_generation_and_evicts_workspace(
        self,
    ) -> None:
        manager, docker = _manager(pool_size=2)

        async def run():
            a = await manager.get_workspace(
                "alice", "agent-1", "s1", "w1",
                physical_owner="session-slot:0",
                workspace_root="/slots/slot-0",
                physical_generation=1,
            )
            again = await manager.get_workspace(
                "alice", "agent-1", "s1", "w1",
                physical_owner="session-slot:0",
                workspace_root="/slots/slot-0",
                physical_generation=1,
            )
            b = await manager.get_workspace(
                "alice", "agent-1", "s1", "w1",
                physical_owner="session-slot:1",
                workspace_root="/slots/slot-1",
                physical_generation=2,
            )
            self.assertIs(a, again)
            self.assertIsNot(a, b)
            self.assertTrue(a.closed)
            self.assertEqual(b._container_name, "as-ws-slot-1")
            await manager.evict_workspace("w1")
            return b

        b = asyncio.run(run())
        self.assertTrue(b.closed)
        self.assertIsNone(manager.find_workspace_by_id("w1"))

    def test_slot_binding_requires_both_params(self) -> None:
        manager, docker = _manager(pool_size=2)

        async def run():
            return await manager.get_workspace(
                "alice", "agent-1", "s1", "w1", workspace_root="/slots/slot-0"
            )

        with self.assertRaises(ValueError):
            asyncio.run(run())

    def test_zero_pool_size_creates_on_demand_container(self) -> None:
        manager, docker = _manager(pool_size=0)

        async def run():
            return await manager.get_workspace("alice", "agent-1", "s1", "w1")

        ws = asyncio.run(run())
        self.assertTrue(ws._on_demand)
        self.assertIn("-on-", ws._container_name)
        self.assertEqual(len(docker.containers.containers_map), 1)
        self.assertEqual(ws.refresh_heartbeat_interval, 0.0)

    def test_cleanup_pool_deletes_containers_volume_and_cache(self) -> None:
        manager, docker = _manager(pool_size=2)

        async def run():
            ws = await manager.get_workspace("alice", "agent-1", "s1", "w1")
            await manager.cleanup_pool("agent-1")
            return ws

        ws = asyncio.run(run())
        self.assertEqual(docker.containers.containers_map, {})
        self.assertTrue(ws.closed)
        pool_hash = manager._pool_hash(physical_owner_key("alice", "agent-1"))
        self.assertIn(f"as-ws-vol-{pool_hash}", docker.volumes.removed)
        self.assertIsNone(manager.find_workspace_by_id("w1"))

    def test_invalidate_pool_size_clears_cache(self) -> None:
        manager, _ = _manager(pool_size=2)
        manager._pool_sizes._cache["agent-1"] = (999999.0, 2)
        manager.invalidate_pool_size("agent-1")
        self.assertNotIn("agent-1", manager._pool_sizes._cache)

    def test_touch_pool_updates_last_used(self) -> None:
        manager, _ = _manager(pool_size=1)
        manager.touch_pool("hash-1")
        self.assertIn("hash-1", manager._pool_last_used)

    def test_sweep_once_removes_idle_pool(self) -> None:
        manager, docker = _manager(pool_size=1)

        async def run():
            ws = await manager.get_workspace("alice", "agent-1", "s1", "w1")
            ws._run_active = False
            pool_hash = manager._pool_hash(physical_owner_key("alice", "agent-1"))
            manager._pool_last_used[pool_hash] = 0.0
            manager._pool_idle_ttl = 0.0
            await manager._sweep_once()
            return ws

        ws = asyncio.run(run())
        self.assertEqual(docker.containers.containers_map, {})
        self.assertTrue(ws.closed)

    def test_sweep_skips_active_run(self) -> None:
        manager, docker = _manager(pool_size=1)

        async def run():
            ws = await manager.get_workspace("alice", "agent-1", "s1", "w1")
            ws._run_active = True
            manager._pool_idle_ttl = 0.0
            await manager._sweep_once()
            return ws

        ws = asyncio.run(run())
        self.assertEqual(len(docker.containers.containers_map), 1)
        self.assertFalse(ws.closed)

    def test_cleanup_does_not_collide_on_sanitized_labels(self) -> None:
        manager, docker = _manager(pool_size=1)

        async def run():
            await manager.get_workspace("alice", "orchestration:DEAL", "s1", "w1")
            await manager.get_workspace("alice", "orchestration-DEAL", "s1", "w2")
            await manager.cleanup_pool("orchestration:DEAL")
            return manager.find_workspace_by_id("w2")

        remaining = asyncio.run(run())
        names = list(docker.containers.containers_map)
        self.assertEqual(len(names), 1)
        self.assertIsNotNone(remaining)
        # 未清理目标的容器仍带自己的 owner hash 标签
        from bocomadp.adapters.bocomagent.workspace.workspace_pool import (
            POOL_OWNER_HASH_LABEL,
            owner_hash_label,
        )

        labels = docker.containers.containers_map[names[0]].attrs[
            "Config"
        ]["Labels"]
        self.assertEqual(
            labels[POOL_OWNER_HASH_LABEL],
            owner_hash_label("orchestration-DEAL"),
        )

    def test_business_pool_isolated_across_users_and_debug_pool_isolated(self) -> None:
        """业务池按 user::agent 隔离，调试池按 user 隔离，互不串池。"""
        manager, _ = _manager(pool_size=1)

        async def run():
            ws_a = await manager.get_workspace("alice", "agent-1", "s1", "w1")
            ws_b = await manager.get_workspace("bob", "agent-1", "s2", "w2")
            ws_a2 = await manager.get_workspace(
                "alice", "agent-1", "s3", "w3"
            )
            ws_debug_a = await manager.get_workspace(
                "alice", "debug:alice", "s4", "w4"
            )
            ws_debug_b = await manager.get_workspace(
                "bob", "debug:bob", "s5", "w5"
            )
            return (
                ws_a._container_name,
                ws_b._container_name,
                ws_a2._container_name,
                ws_debug_a._container_name,
                ws_debug_b._container_name,
            )

        c_a, c_b, c_a2, c_debug_a, c_debug_b = asyncio.run(run())
        # 同用户同智能体的不同会话复用同一池容器（pool_size=1）
        self.assertEqual(c_a, c_a2)
        # 不同用户同智能体落到各自池容器——用户级物理隔离
        self.assertNotEqual(c_a, c_b)
        # 调试池按用户彼此隔离，且不与业务池共用
        self.assertNotEqual(c_debug_a, c_debug_b)
        self.assertNotEqual(c_debug_a, c_a)

    def test_close_all_only_deletes_own_scope(self) -> None:
        docker = _FakeDocker()
        manager_a, _ = _manager(pool_size=1, docker=docker, scope="scope-a")
        manager_b, _ = _manager(pool_size=1, docker=docker, scope="scope-b")

        async def run():
            await manager_a.get_workspace("alice", "agent-1", "s1", "w1")
            await manager_b.get_workspace("alice", "agent-2", "s1", "w2")
            await manager_a.close_all()

        asyncio.run(run())
        remaining = list(docker.containers.containers_map.values())
        self.assertEqual(len(remaining), 1)
        labels = remaining[0].attrs["Config"]["Labels"]
        self.assertEqual(labels[ld.POOL_SCOPE_LABEL], "scope-b")


    def test_prewarm_creates_pool_and_preheats_gateways(self) -> None:
        manager, docker = _manager(pool_size=2)
        sizes = {"owner-a": 2, "owner-zero": 0}

        async def fake_pool_size(owner: str) -> int:
            return sizes.get(owner, 1)

        preheat = AsyncMock(return_value=True)
        manager._get_pool_size = fake_pool_size  # type: ignore[method-assign]
        manager.preheat_gateway = preheat  # type: ignore[method-assign]

        async def run():
            return await manager.prewarm(
                owners=["owner-a", "owner-zero"],
                users=["alice", "bob"],
                concurrency=2,
            )

        result = asyncio.run(run())
        # owner-a 按 pool_size=2 预热 × 2 用户 = 4 容器；owner-zero 跳过
        self.assertEqual(result, {"containers": 4, "gateways": 4})
        self.assertEqual(len(docker.containers.containers_map), 4)
        self.assertEqual(preheat.await_count, 4)
        # 预热容器按 user::owner 物理键命名，与会话命中键一致
        expected = {
            f"as-ws-{manager._pool_hash(physical_owner_key(u, 'owner-a'))}-{i}"
            for u in ("alice", "bob")
            for i in (0, 1)
        }
        self.assertTrue(expected.issubset(set(docker.containers.containers_map)))

class LocalDockerWorkspaceTests(unittest.TestCase):
    def test_workspace_paths_and_active_mark(self) -> None:
        cls = ld.LocalDockerPoolWorkspace
        manager, _ = _manager(pool_size=1)
        ws = cls(
            workspace_id="w1",
            session_id="s1",
            owner="agent-1",
            pool_hash="hash-1",
            container_name="c1",
            manager=manager,
            gateway_port=5600,
        )
        self.assertEqual(ws.workdir, "/workspace/sessions/s1")
        self.assertEqual(ws.gateway_port, 5600)
        self.assertEqual(ws._gateway_home, "/root/.agentscope")
        ws._backend = SimpleNamespace(join_path=posixpath.join)
        self.assertEqual(ws._skills_dir, "/workspace/shared/skills")
        self.assertEqual(ws._mcp_file, "/workspace/shared/.mcp")
        ws.set_run_active(True)
        self.assertTrue(ws._run_active)
        asyncio.run(ws.refresh_active())
        self.assertIn("hash-1", manager._pool_last_used)

    def test_refresh_heartbeat_interval_zero_for_on_demand(self) -> None:
        cls = ld.LocalDockerPoolWorkspace
        manager, _ = _manager(pool_size=1)
        ws = cls(
            workspace_id="w1",
            session_id="s1",
            owner="agent-1",
            pool_hash="hash-1",
            container_name="c1",
            manager=manager,
            on_demand=True,
            refresh_heartbeat_interval=3600,
        )
        self.assertEqual(ws.refresh_heartbeat_interval, 0.0)


class BackendSelectionTests(unittest.TestCase):
    def tearDown(self) -> None:
        wk.reset_k8s_manager()

    def test_manager_for_config_selects_local_docker(self) -> None:
        created = MagicMock()
        with patch.dict(
            os.environ,
            {"WORKSPACE_BACKEND": "local_docker", "ADP_LOCAL_DOCKER_IMAGE": "test-workspace:local"},
        ), patch(
            "bocomadp.adapters.bocomagent.workspace.local_docker_workspace.LocalDockerPoolManager",
            return_value=created,
        ):
            manager = wk._manager_for_config("local_docker")
        self.assertIs(manager, created)
        self.assertEqual(wk.get_k8s_manager(), created)

    def test_effective_backend_prefers_env_over_stale_agent_config(self) -> None:
        with patch.dict(os.environ, {"WORKSPACE_BACKEND": "local_docker"}):
            self.assertEqual(
                wk._effective_workspace_backend("k8s"), "local_docker"
            )
        with patch.dict(os.environ, {"WORKSPACE_BACKEND": "k8s"}):
            self.assertEqual(
                wk._effective_workspace_backend("local_docker"), "k8s"
            )
        with patch.dict(os.environ, {"WORKSPACE_BACKEND": "local"}):
            self.assertEqual(wk._effective_workspace_backend("k8s"), "k8s")

    def test_local_docker_validate_warns_in_all_envs(self) -> None:
        from bocomadp.config import PlatformSettings

        with patch.dict(
            os.environ,
            {
                "ENV": "sit",
                "WORKSPACE_BACKEND": "local_docker",
                "ONLINE_SEARCH_API_BASE_URL": "http://search.local",
            },
            clear=False,
        ):
            warnings = PlatformSettings.from_env().validate()
        self.assertTrue(any("local_docker" in item for item in warnings))

        # 生产允许 local_docker 作为临时后端，但必须保留告警（docker.sock 风险）
        with patch.dict(
            os.environ,
            {
                "ENV": "prd",
                "WORKSPACE_BACKEND": "local_docker",
                "ONLINE_SEARCH_API_BASE_URL": "http://search.local",
            },
            clear=False,
        ):
            prd_warnings = PlatformSettings.from_env().validate()
        self.assertTrue(any("local_docker" in item for item in prd_warnings))
        self.assertTrue(any("迁移" in item for item in prd_warnings))

    def test_get_workspace_uses_orchestration_owner(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency.concurrency_target import (
            bind_current_orchestration,
            reset_current_orchestration,
        )

        captured: dict = {}

        class _Mgr:
            async def get_workspace(self, user_id, agent_id, session_id, workspace_id):
                captured.update(
                    user_id=user_id,
                    agent_id=agent_id,
                    session_id=session_id,
                    workspace_id=workspace_id,
                )
                return SimpleNamespace(workspace_id=workspace_id)

        token = bind_current_orchestration("INTENT.DEAL")
        try:
            with patch.object(wk, "_manager_for_config", return_value=_Mgr()), patch.object(
                wk, "derived_workspace_id", return_value="w1"
            ):
                asyncio.run(
                    wk.get_k8s_workspace(
                        user_id="alice",
                        agent_code="sub",
                        session_id="s1",
                        family_code="main",
                    )
                )
        finally:
            reset_current_orchestration(token)
        self.assertEqual(captured["agent_id"], "orchestration:INTENT.DEAL")

    def test_get_workspace_resolves_session_orchestration_without_header(self) -> None:
        captured: dict = {}

        class _Mgr:
            async def get_workspace(self, user_id, agent_id, session_id, workspace_id):
                captured["agent_id"] = agent_id
                return SimpleNamespace(workspace_id=workspace_id)

        async def fake_resolve(session_id: str):
            if session_id == "s1":
                return ("orchestration", "INTENT.SESSION")
            return None

        with patch.object(wk, "_manager_for_config", return_value=_Mgr()), patch.object(
            wk, "derived_workspace_id", return_value="w1"
        ), patch(
            "bocomadp.adapters.bocomagent.concurrency.session_targets.resolve_session_target",
            side_effect=fake_resolve,
        ):
            asyncio.run(
                wk.get_k8s_workspace(
                    user_id="alice",
                    agent_code="main",
                    session_id="s1",
                )
            )
        self.assertEqual(captured["agent_id"], "orchestration:INTENT.SESSION")


if __name__ == "__main__":
    unittest.main()
