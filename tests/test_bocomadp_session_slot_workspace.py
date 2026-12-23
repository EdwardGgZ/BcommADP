"""通用槽位复用接入层测试（fake manager，不依赖真实沙箱）。"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    async def get_workspace(
        self,
        user_id,
        agent_id,
        session_id,
        workspace_id=None,
        *,
        physical_owner=None,
        workspace_root=None,
    ):
        self.calls.append((user_id, agent_id, physical_owner, workspace_root))
        return _FakeWorkspace(workspace_root, session_id)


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


if __name__ == "__main__":
    unittest.main()
