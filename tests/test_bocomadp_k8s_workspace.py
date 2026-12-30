"""K8s 沙箱适配与 Workspace 文件门面测试（不依赖真实集群）。"""

from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import patch

from bocomadp.config import PlatformSettings


class K8sConfigTests(unittest.TestCase):
    def test_validate_k8s_requires_kubeconfig_and_prd_rejects_missing(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ENV": "sit",
                "WORKSPACE_BACKEND": "k8s",
                "ADP_K8S_KUBECONFIG": "",
                "KUBECONFIG": "",
                "ONLINE_SEARCH_API_BASE_URL": "http://search.local",
            },
            clear=False,
        ):
            warnings = PlatformSettings.from_env().validate()
        self.assertTrue(any("ADP_K8S_KUBECONFIG" in item for item in warnings))

        with patch.dict(
            os.environ,
            {
                "ENV": "prd",
                "WORKSPACE_BACKEND": "k8s",
                "ADP_K8S_KUBECONFIG": "",
                "KUBECONFIG": "",
                "ONLINE_SEARCH_API_BASE_URL": "http://search.local",
            },
            clear=False,
        ):
            with self.assertRaises(ValueError):
                PlatformSettings.from_env().validate()

        with patch.dict(
            os.environ,
            {
                "ENV": "prd",
                "WORKSPACE_BACKEND": "k8s",
                "ADP_K8S_KUBECONFIG": "/etc/kube/config",
                "ONLINE_SEARCH_API_BASE_URL": "http://search.local",
            },
            clear=False,
        ):
            self.assertEqual(PlatformSettings.from_env().validate(), [])

    def test_workspace_config_defaults_to_k8s(self) -> None:
        settings = PlatformSettings()
        self.assertEqual(
            settings.workspace_config(enabled=True),
            {"enabled": True, "backend": "k8s", "isolation": "session"},
        )


class K8sWorkspacePatchTests(unittest.TestCase):
    def test_workspace_spec_accepts_k8s_and_patch_is_idempotent(self) -> None:
        try:
            from bocomadp.adapters.bocomagent import get_agent_config_policy
            from bocomadp.adapters.bocomagent.workspace.workspace_k8s import (
                install_k8s_workspace_support,
            )
            from bocomagent.config_runtime.spec.workspace_spec import (
                parse_workspace_spec,
            )
            from bocomagent.executor.factory import workspace_toolkit
        except ImportError:  # pragma: no cover - 无 SDK 环境跳过
            self.skipTest("bocomagent SDK 不可用")

        install_k8s_workspace_support()
        install_k8s_workspace_support()
        spec = parse_workspace_spec(
            {"enabled": True, "backend": "k8s", "isolation": "session"}
        )
        self.assertIsNotNone(spec)
        self.assertEqual(spec.backend, "k8s")
        validated = get_agent_config_policy().validate(
            {"workspace": {"enabled": True, "backend": "k8s"}},
            agent_code="agent-1",
        )
        self.assertEqual(validated["workspace"]["backend"], "k8s")
        self.assertTrue(
            getattr(workspace_toolkit.build_workspace_toolkit, "_bocomadp_k8s", False)
        )


class ConcurrencyTargetTests(unittest.TestCase):
    def test_workspace_owner_prefers_current_orchestration(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency.concurrency_target import (
            bind_current_orchestration,
            reset_current_orchestration,
            workspace_owner_key,
        )

        self.assertEqual(workspace_owner_key("sub", "main"), "main")
        self.assertEqual(workspace_owner_key("solo"), "solo")
        token = bind_current_orchestration("INTENT.DEAL")
        try:
            self.assertEqual(
                workspace_owner_key("sub", "main"), "orchestration:INTENT.DEAL"
            )
        finally:
            reset_current_orchestration(token)
        self.assertEqual(workspace_owner_key("sub", "main"), "main")

    def test_key_builders_keep_agent_compat_and_prefix_orchestration(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency.concurrency_target import (
            chat_concurrency_key,
            owner_key,
            pool_key,
            running_slot_key,
        )

        self.assertEqual(owner_key("agent", "a1"), "a1")
        self.assertEqual(owner_key("orchestration", "INTENT.A"), "orchestration:INTENT.A")
        self.assertEqual(
            chat_concurrency_key("agent", "a1"),
            "agentscope:chat_concurrency:a1",
        )
        self.assertEqual(
            pool_key("agent", "a1"), "agentscope:pool:a1"
        )
        self.assertEqual(
            chat_concurrency_key("orchestration", "INTENT.A"),
            "agentscope:chat_concurrency:orchestration:INTENT.A",
        )
        self.assertEqual(
            pool_key("orchestration", "INTENT.A"),
            "agentscope:pool:orchestration:INTENT.A",
        )
        self.assertEqual(
            running_slot_key("orchestration", "INTENT.A"),
            "agentscope:chat_running:orchestration:INTENT.A",
        )


class _FakeBackend:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    async def write_file(self, path: str, data: bytes) -> None:
        self.files[path] = data

    async def file_exists(self, path: str) -> bool:
        return path in self.files

    async def read_file(self, path: str) -> bytes:
        return self.files[path]

    async def list_dir(self, path: str) -> list[str]:
        prefix = path.rstrip("/") + "/"
        return [
            name[len(prefix):]
            for name in self.files
            if name.startswith(prefix) and "/" not in name[len(prefix):]
        ]

    async def stat(self, path: str):
        from types import SimpleNamespace

        return SimpleNamespace(size=len(self.files.get(path, b"")))


class _FakeWorkspace:
    def __init__(self, workdir: str) -> None:
        self.workdir = workdir
        self.backend = _FakeBackend()

    def get_backend(self):
        return self.backend


class WorkspaceFilesK8sTests(unittest.TestCase):
    def test_files_scoped_to_session_workdir(self) -> None:
        """文件门面必须写入 workspace.workdir 下的会话目录，不共用固定 /workspace。"""
        try:
            from bocomadp.adapters.bocomagent.workspace.workspace_files import (
                BocomAgentWorkspaceFiles,
            )
        except ImportError:  # pragma: no cover
            self.skipTest("bocomagent SDK 不可用")

        workspaces = {
            "s1": _FakeWorkspace("/workspace/sessions/s1"),
            "s2": _FakeWorkspace("/workspace/sessions/s2"),
        }
        port = BocomAgentWorkspaceFiles()

        async def fake_get_k8s_workspace(*, session_id, **_kwargs):
            return workspaces[session_id]

        async def run() -> tuple[str | None, list[dict], list[dict], bytes | None]:
            rel = await port.write_input(
                user_id="alice",
                agent_code="agent-1",
                session_id="s1",
                isolation="session",
                filename="a.txt",
                content=b"hello",
            )
            await workspaces["s1"].backend.write_file(
                "/workspace/sessions/s1/outputs/report.md", b"s1-data"
            )
            await workspaces["s2"].backend.write_file(
                "/workspace/sessions/s2/outputs/report.md", b"s2-data"
            )
            out1 = await port.list_outputs(
                user_id="alice",
                agent_code="agent-1",
                session_id="s1",
                isolation="session",
            )
            out2 = await port.list_outputs(
                user_id="alice",
                agent_code="agent-1",
                session_id="s2",
                isolation="session",
            )
            data = await port.read_output(
                user_id="alice",
                agent_code="agent-1",
                session_id="s1",
                isolation="session",
                filename="report.md",
            )
            return rel, out1, out2, data

        with patch(
            "bocomadp.adapters.bocomagent.workspace.workspace_files.get_k8s_workspace",
            side_effect=fake_get_k8s_workspace,
        ), patch(
            "bocomadp.adapters.bocomagent.workspace.workspace_files._configured_backend",
            return_value="k8s",
        ), patch.object(
            BocomAgentWorkspaceFiles, "enabled", return_value=True
        ):
            rel, out1, out2, data = asyncio.run(run())
        self.assertEqual(rel, "inputs/a.txt")
        self.assertEqual(
            workspaces["s1"].backend.files["/workspace/sessions/s1/inputs/a.txt"],
            b"hello",
        )
        self.assertEqual(out1, [{"name": "report.md", "size": 7}])
        self.assertEqual(out2, [{"name": "report.md", "size": 7}])
        self.assertEqual(data, b"s1-data")


class SharedPvcRoutingTests(unittest.TestCase):
    def test_get_k8s_workspace_uses_user_and_family_agent_key(self) -> None:
        """箱键为 (user, family or agent)，缓存键仍为 session 级。"""
        try:
            from bocomadp.adapters.bocomagent.workspace import workspace_k8s as w
        except ImportError:  # pragma: no cover
            self.skipTest("bocomagent SDK 不可用")

        calls: list[tuple] = []

        class _FakeManager:
            async def get_workspace(self, user_id, agent_id, session_id, workspace_id):
                calls.append((user_id, agent_id, session_id, workspace_id))
                return "ws"

        expected_id = w.derived_workspace_id(session_id="sess-1")
        with patch.object(w, "_manager_for_config", return_value=_FakeManager()):
            asyncio.run(
                w.get_k8s_workspace(
                    user_id="u-1",
                    agent_code="worker-agent",
                    session_id="sess-1",
                    family_code="leader-agent",
                )
            )
            asyncio.run(
                w.get_k8s_workspace(
                    user_id="u-1",
                    agent_code="solo-agent",
                    session_id="sess-1",
                )
            )

        self.assertEqual(
            calls[0], ("u-1", "leader-agent", "sess-1", expected_id)
        )
        self.assertEqual(calls[1], ("u-1", "solo-agent", "sess-1", expected_id))

    def test_derived_workspace_id_is_session_scoped(self) -> None:
        """不同会话必须得到不同缓存键，避免复用同一 workdir。"""
        try:
            from bocomadp.adapters.bocomagent.workspace import workspace_k8s as w
        except ImportError:  # pragma: no cover
            self.skipTest("bocomagent SDK 不可用")

        a = w.derived_workspace_id(session_id="sess-a")
        b = w.derived_workspace_id(session_id="sess-b")
        self.assertNotEqual(a, b)
        self.assertEqual(a, w.derived_workspace_id(session_id="sess-a"))
        from bocomagent.workspace_runtime.context import WorkspaceContext
        from bocomagent.workspace_runtime.isolation import derive_workspace_id

        expected = derive_workspace_id(
            WorkspaceContext(user_id="", session_id="sess-a", agent_code=""),
            "session",
        )
        self.assertEqual(a, expected)


class SharedPvcSlotModeTests(unittest.TestCase):
    """槽位模式与 K8s 共享 PVC 管理器的收敛行为。"""

    def _manager(self):
        from bocomadp.adapters.bocomagent.workspace.shared_pvc_workspace import (
            SharedPvcK8sWorkspaceManager,
        )

        return SharedPvcK8sWorkspaceManager(
            max_active_pods=5,
            kubeconfig="/tmp/kubeconfig",
        )

    @staticmethod
    def _call_slot_workspace(manager, **kwargs):
        from types import SimpleNamespace

        async def fake_route(*args, **kw):
            captured.update(kw)
            captured["route_args"] = args
            return "as-ws-slot-0"

        captured: dict = {}

        async def fake_build(**kw):
            return SimpleNamespace(
                workdir=f"/workspace/sessions/{kw['session_id']}"
            )

        manager._route_pod = fake_route
        manager._build_and_start = fake_build

        async def fail_pool_size(_agent_id):
            raise AssertionError("槽位模式不应再按场景配额读取池大小")

        manager._get_pool_size = fail_pool_size
        return manager.get_workspace(
            "alice",
            "agent-1",
            "s1",
            workspace_id=kwargs.pop("workspace_id", "s1"),
            **kwargs,
        ), captured

    def test_slot_mode_forces_single_pod_and_slot_shared_pvc(self) -> None:
        try:
            from bocomadp.adapters.bocomagent.workspace.shared_pvc_workspace import (
                SLOT_SHARED_PVC_SCOPE,
                _slot_shared_pvc_name,
            )
        except ImportError:  # pragma: no cover - 无 SDK 环境跳过
            self.skipTest("bocomagent SDK 不可用")

        manager = self._manager()
        coro, captured = self._call_slot_workspace(
            manager,
            physical_owner="session-slot:3",
            workspace_root="/tmp/slots/slot-3",
        )
        ws = asyncio.run(coro)
        self.assertEqual(ws.workdir, "/workspace/sessions/s1")
        self.assertEqual(captured["route_args"][3], 1)
        self.assertTrue(captured["slot_mode"])
        self.assertEqual(captured["resource_owner"], "session-slot:3")
        self.assertEqual(
            captured["agent_shared_pvc_name"], _slot_shared_pvc_name()
        )
        self.assertEqual(SLOT_SHARED_PVC_SCOPE, "__session_slot_shared__")

    def test_prewarm_and_real_session_use_same_slot_shared_pvc(self) -> None:
        try:
            from bocomadp.adapters.bocomagent.workspace.shared_pvc_workspace import (
                _slot_shared_pvc_name,
            )
        except ImportError:  # pragma: no cover - 无 SDK 环境跳过
            self.skipTest("bocomagent SDK 不可用")

        manager_pre = self._manager()
        coro_pre, pre = self._call_slot_workspace(
            manager_pre,
            physical_owner="session-slot:0",
            workspace_root="/tmp/slots/slot-0",
            workspace_id="s1",
        )
        asyncio.run(coro_pre)
        manager_real = self._manager()
        coro_real, real = self._call_slot_workspace(
            manager_real,
            physical_owner="session-slot:0",
            workspace_root="/tmp/slots/slot-0",
            workspace_id="s2",
        )
        asyncio.run(coro_real)
        self.assertEqual(
            pre["agent_shared_pvc_name"], real["agent_shared_pvc_name"]
        )
        self.assertEqual(real["agent_shared_pvc_name"], _slot_shared_pvc_name())
        self.assertEqual(pre["resource_owner"], "session-slot:0")
        self.assertEqual(real["resource_owner"], "session-slot:0")
        self.assertEqual(pre["route_args"][3], 1)
        self.assertTrue(pre["slot_mode"] and real["slot_mode"])

    def test_non_slot_mode_keeps_agent_pool_size_and_agent_shared_pvc(
        self,
    ) -> None:
        try:
            from bocomadp.adapters.bocomagent.workspace.shared_pvc_workspace import (
                SharedPvcK8sWorkspaceManager,
            )
        except ImportError:  # pragma: no cover - 无 SDK 环境跳过
            self.skipTest("bocomagent SDK 不可用")

        from types import SimpleNamespace

        manager = self._manager()
        captured: dict = {}

        async def fake_pool_size(_agent_id):
            return 7

        async def fake_route(*args, **kw):
            captured["route_args"] = args
            captured.update(kw)
            return "as-ws-agent-1"

        async def fake_build(**kw):
            return SimpleNamespace(
                workdir=f"/workspace/sessions/{kw['session_id']}"
            )

        manager._get_pool_size = fake_pool_size
        manager._route_pod = fake_route
        manager._build_and_start = fake_build
        asyncio.run(
            manager.get_workspace(
                "alice", "agent-1", "s1", workspace_id="s1"
            )
        )
        self.assertEqual(captured["route_args"][3], 7)
        self.assertFalse(captured["slot_mode"])
        self.assertEqual(captured["resource_owner"], "agent-1")
        self.assertEqual(
            captured["agent_shared_pvc_name"],
            SharedPvcK8sWorkspaceManager.get_workspace.__globals__[
                "_k8s_safe_name"
            ](
                __import__("hashlib")
                .blake2b(b"agent-1", digest_size=8)
                .hexdigest()
            ),
        )

    def test_cache_rejects_stale_generation_and_evicts_workspace(
        self,
    ) -> None:
        try:
            self._manager()
        except ImportError:  # pragma: no cover - 无 SDK 环境跳过
            self.skipTest("bocomagent SDK 不可用")

        class _WS:
            def __init__(self, workdir: str) -> None:
                self.workdir = workdir
                self.closed = False

            async def close(self) -> None:
                self.closed = True

        manager = self._manager()
        built: list[_WS] = []

        async def fake_route(*args, **kw):
            return "as-ws-slot-0"

        async def fake_build(**kw):
            ws = _WS(f"/workspace/sessions/{kw['session_id']}")
            built.append(ws)
            return ws

        manager._route_pod = fake_route
        manager._build_and_start = fake_build

        async def run():
            a = await manager.get_workspace(
                "alice",
                "agent-1",
                "s1",
                workspace_id="w1",
                physical_owner="session-slot:0",
                workspace_root="/tmp/slots/slot-0",
                physical_generation=1,
            )
            again = await manager.get_workspace(
                "alice",
                "agent-1",
                "s1",
                workspace_id="w1",
                physical_owner="session-slot:0",
                workspace_root="/tmp/slots/slot-0",
                physical_generation=1,
            )
            b = await manager.get_workspace(
                "alice",
                "agent-1",
                "s1",
                workspace_id="w1",
                physical_owner="session-slot:1",
                workspace_root="/tmp/slots/slot-1",
                physical_generation=2,
            )
            self.assertIs(a, again)
            self.assertIsNot(a, b)
            self.assertTrue(a.closed)
            self.assertEqual(len(built), 2)
            await manager.evict_workspace("w1")
            return b

        b = asyncio.run(run())
        self.assertTrue(b.closed)
        self.assertIsNone(manager.find_workspace_by_id("w1"))

    def test_physical_owner_and_workspace_root_must_be_paired(self) -> None:
        try:
            self._manager()
        except ImportError:  # pragma: no cover - 无 SDK 环境跳过
            self.skipTest("bocomagent SDK 不可用")
        manager = self._manager()
        with self.assertRaises(ValueError):
            asyncio.run(
                manager.get_workspace(
                    "alice",
                    "agent-1",
                    "s1",
                    workspace_id="s1",
                    physical_owner="session-slot:0",
                )
            )

    def test_slot_pool_pod_labels_and_persistent_flag(self) -> None:
        try:
            from bocomadp.adapters.bocomagent.workspace.shared_pvc_workspace import (
                POOL_OWNER_HASH_LABEL,
                POOL_PERSISTENT_LABEL,
            )
            from bocomadp.adapters.bocomagent.workspace.workspace_pool import (
                owner_hash_label,
            )
            import kubernetes_asyncio  # noqa: F401
        except ImportError:  # pragma: no cover - 无 SDK/K8s 依赖跳过
            self.skipTest("bocomagent SDK 或 kubernetes_asyncio 不可用")

        manager = self._manager()
        created: list = []

        class _FakeV1:
            async def create_namespaced_pod(self, namespace, pod):
                created.append(pod)

        async def fake_connect():
            return None

        manager._k8s_connect = fake_connect
        manager._k8s_v1 = _FakeV1()
        asyncio.run(
            manager._create_pool_pod(
                "as-ws-slot-0",
                "slot-hash",
                "agent-1",
                "shared-pvc",
                False,
                "slot-pvc",
                resource_owner="session-slot:0",
                persistent=True,
            )
        )
        labels = created[0].metadata.labels
        self.assertEqual(labels[POOL_PERSISTENT_LABEL], "true")
        self.assertEqual(
            labels[POOL_OWNER_HASH_LABEL],
            owner_hash_label("session-slot:0"),
        )
        self.assertEqual(labels["agentscope.agent_id"], "session-slot-0")
        self.assertEqual(labels[manager.POOL_LABEL_AGENT], "slot-hash")

    def test_sweeper_skips_idle_recycle_for_persistent_slot_pods(self) -> None:
        try:
            from bocomadp.adapters.bocomagent.workspace.shared_pvc_workspace import (
                POOL_PERSISTENT_LABEL,
            )
            import kubernetes_asyncio  # noqa: F401
        except ImportError:  # pragma: no cover - 无 SDK/K8s 依赖跳过
            self.skipTest("bocomagent SDK 或 kubernetes_asyncio 不可用")

        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace

        manager = self._manager()
        manager._pool_idle_ttl = 1.0
        deleted: list[str] = []

        old = datetime.now(timezone.utc) - timedelta(hours=2)
        pod = SimpleNamespace(
            metadata=SimpleNamespace(
                name="as-ws-slot-0",
                labels={
                    manager.POOL_LABEL_AGENT: "slot-hash",
                    POOL_PERSISTENT_LABEL: "true",
                },
                annotations={},
                creation_timestamp=old,
                deletion_timestamp=None,
            ),
            status=SimpleNamespace(
                phase="Running",
                container_statuses=[SimpleNamespace(ready=True)],
            ),
        )

        class _FakeV1:
            async def list_namespaced_pod(self, namespace, label_selector):
                return SimpleNamespace(items=[pod])

            async def delete_namespaced_pod(self, name, namespace):
                deleted.append(name)

        async def fake_connect():
            return None

        async def fake_pool_busy(_agent_hash):
            return False

        async def fake_evict(_pod_name):
            return None

        manager._k8s_connect = fake_connect
        manager._k8s_v1 = _FakeV1()
        manager._pool_busy = fake_pool_busy
        manager._evict_ws_for_pod = fake_evict
        asyncio.run(manager._sweep_pool())
        self.assertEqual(deleted, [])


if __name__ == "__main__":
    unittest.main()
