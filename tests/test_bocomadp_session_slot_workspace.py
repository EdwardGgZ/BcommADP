"""通用槽位复用接入层测试（fake manager，不依赖真实沙箱）。"""

from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bocomadp.adapters.bocomagent.session_slot import session_slot_workspace as ssw
from bocomadp.adapters.bocomagent.session_slot.session_archive import archive_key


class _FakeWorkspace:
    def __init__(self, workspace_root: str, session_id: str) -> None:
        self.workdir = str(
            Path(workspace_root) / "sessions" / session_id
        )


class _FakeManager:
    """记录物理键/工作区根，并把工作区根当作 SDK 可见的挂载目录。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str | None, str | None]] = []
        self.generations: list[int | None] = []
        self.evicted: list[str] = []

    async def get_workspace(
        self,
        user_id,
        agent_id,
        session_id,
        workspace_id=None,
        *,
        physical_owner=None,
        workspace_root=None,
        physical_generation=None,
    ):
        self.calls.append((user_id, agent_id, physical_owner, workspace_root))
        self.generations.append(physical_generation)
        return _FakeWorkspace(workspace_root, session_id)

    async def evict_workspace(self, workspace_id: str) -> None:
        self.evicted.append(workspace_id)


class SessionSlotWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.env = {
            "ADP_SESSION_SLOT_ENABLED": "1",
            "ADP_MAX_CONTAINERS": "2",
            "ADP_SESSION_SLOT_IDLE_TTL": "100",
            "ADP_SESSION_SLOT_SWEEP_INTERVAL": "1000",
            "ADP_SESSION_SLOT_TENANT": "default",
            "ADP_SESSION_SLOT_LEDGER": "memory",
            "ADP_SESSION_SLOT_WORKDIR_ROOT": str(self.root / "work"),
            "ADP_SESSION_SLOT_ARCHIVE_ROOT": str(self.root / "archive"),
        }
        self._patcher = patch.dict(os.environ, self.env, clear=False)
        self._patcher.start()
        self.manager = _FakeManager()

    def tearDown(self) -> None:
        import asyncio

        asyncio.get_event_loop().run_until_complete(
            ssw.close_session_slot_workspace()
        )
        self._patcher.stop()
        self._tmp.cleanup()

    def _runtime(self) -> ssw.SessionSlotWorkspace:
        runtime = ssw.get_session_slot_workspace(self.manager)
        assert runtime is not None
        return runtime

    async def test_disabled_by_default(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(ssw.get_session_slot_workspace(self.manager))

    async def test_prewarm_builds_every_slot_without_occupying(self) -> None:
        runtime = self._runtime()
        result = await runtime.prewarm()

        self.assertEqual(result, {"slots": 2, "containers": 2})
        self.assertEqual(len(self.manager.calls), 2)
        owners = [call[2] for call in self.manager.calls]
        roots = [call[3] for call in self.manager.calls]
        self.assertEqual(owners, ["session-slot:0", "session-slot:1"])
        for index, root in enumerate(roots):
            self.assertEqual(root, str(self.root / "work" / f"slot-{index}"))
        # 预热只建容器，不占用槽位状态
        self.assertTrue(
            all(slot["state"] == "idle" for slot in await runtime.snapshot())
        )

    async def test_prewarm_removes_synthetic_session_dir(self) -> None:
        deleted: list[str] = []

        class _Backend:
            def __init__(self, workdir: str) -> None:
                self.workdir = workdir

            async def delete_path(self, path: str) -> None:
                deleted.append(path)

        class _Ws:
            def __init__(self, workdir: str) -> None:
                self.workdir = workdir
                self._backend = _Backend(workdir)

            def get_backend(self):
                return self._backend

        class _Manager(_FakeManager):
            async def get_workspace(self, *args, **kwargs):  # type: ignore[no-untyped-def]
                root = kwargs.get("workspace_root") or ""
                sid = kwargs.get("session_id") or ""
                return _Ws(str(Path(root) / "sessions" / sid))

        self.manager = _Manager()
        runtime = self._runtime()
        result = await runtime.prewarm()

        self.assertEqual(result, {"slots": 2, "containers": 2})
        self.assertEqual(len(deleted), 2)
        self.assertTrue(any("slot_prewarm__" in p for p in deleted))

    async def test_prewarm_tolerates_single_slot_failure(self) -> None:
        class _FlakyManager(_FakeManager):
            async def get_workspace(self, *args, **kwargs):  # type: ignore[no-untyped-def]
                await super().get_workspace(*args, **kwargs)
                if kwargs.get("physical_owner") == "session-slot:1":
                    raise RuntimeError("docker unavailable")

        self.manager = _FlakyManager()
        runtime = self._runtime()
        result = await runtime.prewarm()
        self.assertEqual(result, {"slots": 2, "containers": 1})

    async def test_same_session_skips_restage_in(self) -> None:
        runtime = self._runtime()
        ws = await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s1"
        )
        # 模拟 SDK 在沙箱内写入产物
        outputs = Path(ws.workdir) / "outputs"
        outputs.mkdir(parents=True)
        (outputs / "result.txt").write_bytes(b"fresh")

        await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s1"
        )
        # 第二次获取 workspace 不得用归档旧数据覆盖运行期新产物
        self.assertEqual(
            (outputs / "result.txt").read_bytes(), b"fresh"
        )

    async def test_release_archives_and_clears_then_restores(self) -> None:
        runtime = self._runtime()
        ws = await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s1"
        )
        outputs = Path(ws.workdir) / "outputs"
        outputs.mkdir(parents=True)
        (outputs / "result.txt").write_bytes(b"artifact")

        await runtime.release_session("s1")
        key = archive_key(
            tenant="default", agent="agent-1", user="alice", session="s1"
        )
        archive = ssw.build_archive_store(ssw.SessionSlotConfig.from_env())
        self.assertEqual(
            await archive.get(key, "outputs/result.txt"), b"artifact"
        )
        # 归档成功即删本地会话子树，对象存储成为权威源
        self.assertFalse(Path(ws.workdir).exists())

        restored = await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s1"
        )
        self.assertEqual(
            (Path(restored.workdir) / "outputs" / "result.txt").read_bytes(),
            b"artifact",
        )

    async def test_cross_user_uses_distinct_slot_and_no_leak(self) -> None:
        runtime = self._runtime()
        ws_a = await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s1"
        )
        (Path(ws_a.workdir) / "secret.txt").write_bytes(b"alice")

        ws_b = await runtime.get_workspace(
            user_id="bob", agent="agent-1", session_id="s2"
        )
        self.assertNotEqual(ws_a.workdir, ws_b.workdir)
        self.assertFalse((Path(ws_b.workdir) / "secret.txt").exists())

    async def test_slot_owner_and_root_passed_to_manager(self) -> None:
        runtime = self._runtime()
        await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s1"
        )
        self.assertEqual(len(self.manager.calls), 1)
        user, agent, physical_owner, workspace_root = self.manager.calls[0]
        self.assertEqual((user, agent), ("alice", "agent-1"))
        self.assertEqual(physical_owner, "session-slot:0")
        self.assertEqual(
            workspace_root, str(self.root / "work" / "slot-0")
        )

    async def test_close_one_sticky_session_keeps_slot_busy(self) -> None:
        runtime = self._runtime()
        a = await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s1"
        )
        (Path(a.workdir) / "only-s1.txt").write_bytes(b"data")
        a2 = await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s2"
        )
        (Path(a2.workdir) / "only-s2.txt").write_bytes(b"data")

        await runtime.release_session("s1")
        # s1 子树清空，s2 保留，槽位仍被 alice 占用
        self.assertFalse((Path(a.workdir) / "only-s1.txt").exists())
        self.assertTrue((Path(a2.workdir) / "only-s2.txt").exists())
        self.assertEqual((await runtime.snapshot())[0]["state"], "busy")
        self.assertEqual((await runtime.snapshot())[0]["sessions"], ["s2"])

    async def test_release_session_slot_tracks_task(self) -> None:
        runtime = self._runtime()
        await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s1"
        )
        ssw.release_session_slot("s1")
        self.assertTrue(ssw._release_tasks)
        await asyncio.gather(*list(ssw._release_tasks))
        await asyncio.sleep(0)
        self.assertEqual(
            (await runtime.snapshot())[0]["state"], "idle"
        )
        self.assertNotIn("s1", runtime._session_meta)
        self.assertFalse(ssw._release_tasks)

    async def test_health_check_and_metrics_exposed(self) -> None:
        runtime = self._runtime()
        self.assertTrue(await runtime.health_check())
        self.assertEqual((await runtime.metrics())["slots_idle"], 2)
        await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s1"
        )
        metrics = await runtime.metrics()
        self.assertEqual(metrics["acquire_total"], 1)
        self.assertEqual(metrics["slots_busy"], 1)

    async def test_prewarm_renews_lease_during_slow_slot_init(self) -> None:
        from bocomadp.adapters.bocomagent.session_slot.slot_ledger import (
            MemorySlotLedger,
        )
        from bocomadp.adapters.bocomagent.session_slot.slot_pool import (
            SlotPool,
        )

        class _CountingLedger(MemorySlotLedger):
            def __init__(self, **kwargs) -> None:
                super().__init__(**kwargs)
                self.prewarm_renewals = 0

            async def renew_prewarm(self, token: str, ttl: float) -> bool:
                self.prewarm_renewals += 1
                return await super().renew_prewarm(token, ttl)

        class _SlowManager(_FakeManager):
            async def get_workspace(self, *args, **kwargs):  # type: ignore[no-untyped-def]
                await asyncio.sleep(0.08)
                return await super().get_workspace(*args, **kwargs)

        config = ssw.SessionSlotConfig(
            enabled=True,
            slots=1,
            idle_ttl=100.0,
            tenant="default",
            workdir_root=str(self.root / "work-prewarm"),
            archive_backend="local",
            archive_root=str(self.root / "archive-prewarm"),
            ledger_backend="memory",
            lock_ttl=0.15,
        )
        archive = ssw.build_archive_store(config)
        ledger = _CountingLedger(slots=1)
        manager = _SlowManager()
        pool = SlotPool(
            slots=1,
            archive=archive,
            workdir_root=config.workdir_root,
            sticky_idle_ttl=100.0,
            ledger=ledger,
            lock_ttl=config.lock_ttl,
        )
        runtime = ssw.SessionSlotWorkspace(
            config=config, manager=manager, archive=archive, pool=pool
        )
        try:
            result = await runtime.prewarm()
            self.assertEqual(result, {"slots": 1, "containers": 1})
            self.assertGreaterEqual(ledger.prewarm_renewals, 1)
        finally:
            await runtime.close()

    async def test_manager_failure_rolls_back_slot_and_releases_capacity(
        self,
    ) -> None:
        class _FailOnceManager(_FakeManager):
            def __init__(self) -> None:
                super().__init__()
                self.failed = False
                self.attempts = 0

            async def get_workspace(self, *args, **kwargs):  # type: ignore[no-untyped-def]
                self.attempts += 1
                session_id = kwargs.get("session_id") or args[2]
                if session_id == "boom" and not self.failed:
                    self.failed = True
                    raise RuntimeError("sandbox start failed")
                return await super().get_workspace(*args, **kwargs)

        manager = _FailOnceManager()
        self.manager = manager
        runtime = self._runtime()
        with self.assertRaises(RuntimeError):
            await runtime.get_workspace(
                user_id="alice", agent="agent-1", session_id="boom"
            )
        self.assertEqual(manager.attempts, 1)
        self.assertTrue(
            all(slot["state"] == "idle" for slot in await runtime.snapshot())
        )
        ws = await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s2"
        )
        self.assertTrue(ws.workdir)
        self.assertEqual(len(runtime._session_meta), 1)
        self.assertIn("s2", runtime._session_meta)

    async def test_manager_failure_keeps_existing_binding(self) -> None:
        class _FlakyManager(_FakeManager):
            def __init__(self) -> None:
                super().__init__()
                self.fail = False

            async def get_workspace(self, *args, **kwargs):  # type: ignore[no-untyped-def]
                if self.fail:
                    raise RuntimeError("transient workspace error")
                return await super().get_workspace(*args, **kwargs)

        manager = _FlakyManager()
        self.manager = manager
        runtime = self._runtime()
        await runtime.get_workspace(
            user_id="alice",
            agent="agent-1",
            session_id="s1",
            workspace_id="ws-1",
        )
        manager.fail = True
        with self.assertRaises(RuntimeError):
            await runtime.get_workspace(
                user_id="alice",
                agent="agent-1",
                session_id="s1",
                workspace_id="ws-1",
            )
        snap = (await runtime.snapshot())[0]
        self.assertEqual(snap["state"], "busy")
        self.assertEqual(snap["sessions"], ["s1"])
        self.assertIn("s1", runtime._session_workspaces)
        self.assertNotIn("ws-1", manager.evicted)
        manager.fail = False
        ws = await runtime.get_workspace(
            user_id="alice",
            agent="agent-1",
            session_id="s1",
            workspace_id="ws-1",
        )
        self.assertTrue(ws.workdir)

    async def test_stage_in_failure_rolls_back_slot_and_evicts_workspace(
        self,
    ) -> None:
        runtime = self._runtime()
        with patch.object(
            runtime,
            "_stage_in_via_backend",
            side_effect=RuntimeError("stage in failed"),
        ):
            with self.assertRaises(RuntimeError):
                await runtime.get_workspace(
                    user_id="alice",
                    agent="agent-1",
                    session_id="s-stage",
                    workspace_id="ws-stage",
                )
        self.assertTrue(
            all(slot["state"] == "idle" for slot in await runtime.snapshot())
        )
        self.assertNotIn("s-stage", runtime._session_meta)
        self.assertIn("ws-stage", self.manager.evicted)

    async def test_stale_generation_local_workspace_evicted_on_reacquire(
        self,
    ) -> None:
        from bocomadp.adapters.bocomagent.session_slot.slot_ledger import (
            MemorySlotLedger,
        )
        from bocomadp.adapters.bocomagent.session_slot.slot_pool import (
            SlotPool,
        )

        config = ssw.SessionSlotConfig(
            enabled=True,
            slots=1,
            idle_ttl=100.0,
            tenant="default",
            workdir_root=str(self.root / "work-gen"),
            archive_backend="local",
            archive_root=str(self.root / "archive-gen"),
            ledger_backend="memory",
        )
        archive = ssw.build_archive_store(config)
        ledger = MemorySlotLedger(slots=1)
        manager_a = _FakeManager()
        manager_b = _FakeManager()
        pool_a = SlotPool(
            slots=1,
            archive=archive,
            workdir_root=config.workdir_root,
            sticky_idle_ttl=100.0,
            ledger=ledger,
        )
        pool_b = SlotPool(
            slots=1,
            archive=archive,
            workdir_root=config.workdir_root,
            sticky_idle_ttl=100.0,
            ledger=ledger,
        )
        runtime_a = ssw.SessionSlotWorkspace(
            config=config, manager=manager_a, archive=archive, pool=pool_a
        )
        runtime_b = ssw.SessionSlotWorkspace(
            config=config, manager=manager_b, archive=archive, pool=pool_b
        )
        try:
            await runtime_a.get_workspace(
                user_id="alice",
                agent="agent-1",
                session_id="s1",
                workspace_id="ws-1",
            )
            await runtime_b.get_workspace(
                user_id="alice",
                agent="agent-1",
                session_id="s1",
                workspace_id="ws-1",
            )
            # 另一副本归还后槽位世代变化，本副本仍缓存旧 workspace
            await runtime_b.release_session("s1")
            await runtime_a.get_workspace(
                user_id="alice",
                agent="agent-1",
                session_id="s1",
                workspace_id="ws-1",
            )
            self.assertIn("ws-1", manager_a.evicted)
            self.assertEqual(manager_a.generations, [1, 3])

            # 再次跨副本归还后，本副本调用 release 的账本路径为 no-op，
            # 仍必须清理本地陈旧缓存并驱逐 manager workspace。
            await runtime_b.release_session("s1")
            self.assertIn("s1", runtime_a._session_meta)
            evictions_before = len(manager_a.evicted)
            await runtime_a.release_session("s1")
            self.assertNotIn("s1", runtime_a._session_meta)
            self.assertEqual(len(manager_a.evicted), evictions_before + 1)
        finally:
            await runtime_a.close()
            await runtime_b.close()

    async def test_release_then_other_user_reuses_same_slot(self) -> None:
        with patch.dict(os.environ, {**self.env, "ADP_MAX_CONTAINERS": "1"}):
            runtime = self._runtime()
            ws = await runtime.get_workspace(
                user_id="alice", agent="agent-1", session_id="s1"
            )
            Path(ws.workdir).mkdir(parents=True, exist_ok=True)
            (Path(ws.workdir) / "secret.txt").write_bytes(b"private")

            await runtime.release_session("s1")
            self.assertEqual((await runtime.snapshot())[0]["state"], "idle")

            ws2 = await runtime.get_workspace(
                user_id="bob", agent="agent-1", session_id="s2"
            )
            # 同一槽位（挂载源）被复用，但会话子目录按 session 隔离
            self.assertEqual(
                Path(ws2.workdir).parent, Path(ws.workdir).parent
            )
            self.assertFalse((Path(ws2.workdir) / "secret.txt").exists())


class _SandboxBackend:
    """沙箱内虚拟文件系统：文件只在内存，宿主目录始终为空。

    模拟 K8s/Pod 场景——工作区在 Pod 的 PVC/EmptyDir 内，宿主不可见；
    归档必须经 backend 的 list_dir/read_file 才能读到文件。
    """

    def __init__(self, workdir: str) -> None:
        self.workdir = workdir
        self.files: dict[str, bytes] = {}

    async def list_dir(self, path: str, *, recursive: bool = False) -> list[str]:
        return [f"{self.workdir}/{rel}" for rel in sorted(self.files)]

    async def read_file(self, path: str) -> bytes:
        rel = path[len(self.workdir):].lstrip("/")
        return self.files[rel]

    async def write_file(self, path: str, data: bytes) -> None:
        rel = path[len(self.workdir):].lstrip("/")
        self.files[rel] = data

    async def delete_path(self, path: str) -> None:
        self.files.clear()

    async def exec_shell(self, cmd: list[str], **kwargs) -> None:
        return None


class _SandboxWorkspace:
    def __init__(self, workdir: str) -> None:
        self.workdir = workdir
        self._backend = _SandboxBackend(workdir)

    def get_backend(self):
        return self._backend


class _SandboxManager:
    """按 workspace_id 复用 workspace，模拟 manager 缓存。"""

    def __init__(self) -> None:
        self.workspaces: dict[str, _SandboxWorkspace] = {}

    async def get_workspace(
        self, user_id, agent_id, session_id, workspace_id=None, **kwargs
    ):
        key = workspace_id or session_id
        if key not in self.workspaces:
            self.workspaces[key] = _SandboxWorkspace(
                f"/workspace/sessions/{session_id}"
            )
        return self.workspaces[key]


class SandboxBackendTransferTests(unittest.IsolatedAsyncioTestCase):
    """验证 stage-in/out 经沙箱 backend 搬运（K8s 闭环，宿主目录不可见）。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.env = {
            "ADP_SESSION_SLOT_ENABLED": "1",
            "ADP_MAX_CONTAINERS": "2",
            "ADP_SESSION_SLOT_IDLE_TTL": "100",
            "ADP_SESSION_SLOT_SWEEP_INTERVAL": "1000",
            "ADP_SESSION_SLOT_TENANT": "default",
            "ADP_SESSION_SLOT_LEDGER": "memory",
            "ADP_SESSION_SLOT_WORKDIR_ROOT": str(self.root / "work"),
            "ADP_SESSION_SLOT_ARCHIVE_ROOT": str(self.root / "archive"),
        }
        self._patcher = patch.dict(os.environ, self.env, clear=False)
        self._patcher.start()
        self.manager = _SandboxManager()

    def tearDown(self) -> None:
        import asyncio

        asyncio.get_event_loop().run_until_complete(
            ssw.close_session_slot_workspace()
        )
        self._patcher.stop()
        self._tmp.cleanup()

    def _runtime(self) -> ssw.SessionSlotWorkspace:
        runtime = ssw.get_session_slot_workspace(self.manager)
        assert runtime is not None
        return runtime

    async def test_stage_out_reads_from_sandbox_not_host(self) -> None:
        runtime = self._runtime()
        ws = await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s1"
        )
        # 文件只写入"沙箱内"，宿主目录始终为空
        await ws.get_backend().write_file(
            f"{ws.workdir}/outputs/result.txt", b"sandbox-data"
        )
        host_session = self.root / "work" / "slot-0" / "sessions" / "s1"
        self.assertFalse(host_session.exists())

        await runtime.release_session("s1")
        key = archive_key(
            tenant="default", agent="agent-1", user="alice", session="s1"
        )
        archive = ssw.build_archive_store(ssw.SessionSlotConfig.from_env())
        self.assertEqual(
            await archive.get(key, "outputs/result.txt"), b"sandbox-data"
        )

    async def test_stage_in_restores_into_sandbox(self) -> None:
        runtime = self._runtime()
        ws1 = await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s1"
        )
        await ws1.get_backend().write_file(
            f"{ws1.workdir}/data.txt", b"persisted"
        )
        await runtime.release_session("s1")
        # 沙箱侧已清空
        self.assertEqual(ws1.get_backend().files, {})

        # 重新激活同一会话：从归档恢复到新的沙箱 workspace
        ws2 = await runtime.get_workspace(
            user_id="alice", agent="agent-1", session_id="s1"
        )
        self.assertIn("data.txt", ws2.get_backend().files)
        self.assertEqual(ws2.get_backend().files["data.txt"], b"persisted")
        host_session = self.root / "work" / "slot-0" / "sessions" / "s1"
        self.assertFalse(host_session.exists())


class WorkspacePrewarmStartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_init_does_not_block_on_prewarm_and_shutdown_cancels_it(self) -> None:
        from bocomadp.adapters.bocomagent import startup as startup_mod
        from bocomadp.adapters.bocomagent.session_slot import session_slot_workspace as ssw
        from bocomadp.adapters.bocomagent.workspace import workspace_k8s as wsk

        gate = asyncio.Event()
        started = asyncio.Event()

        async def slow_prewarm() -> None:
            started.set()
            await gate.wait()

        step = startup_mod.WorkspacePrewarmStartup()
        with patch.object(ssw, "slot_mode_enabled", return_value=True), patch.object(
            ssw, "prewarm_session_slots", new=slow_prewarm
        ), patch.object(
            ssw, "close_session_slot_workspace", new=AsyncMock()
        ) as close_slot, patch.object(
            wsk, "close_k8s_workspaces", new=AsyncMock()
        ) as close_k8s:
            await asyncio.wait_for(step.init(None), timeout=1)
            await asyncio.wait_for(started.wait(), timeout=1)
            task = step._prewarm_task
            self.assertIsNotNone(task)
            self.assertFalse(task.done())
            await asyncio.wait_for(step.shutdown(None), timeout=1)
            self.assertTrue(task.done())
            close_slot.assert_awaited_once()
            close_k8s.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
