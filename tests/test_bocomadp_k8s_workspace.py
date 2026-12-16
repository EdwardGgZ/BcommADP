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
            from bocomadp.adapters.bocomagent.workspace_k8s import (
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
    def __init__(self) -> None:
        self.workdir = "/workspace"
        self.backend = _FakeBackend()

    def get_backend(self):
        return self.backend


class WorkspaceFilesK8sTests(unittest.TestCase):
    def test_write_input_list_and_read_outputs_via_k8s_backend(self) -> None:
        try:
            from bocomadp.adapters.bocomagent.workspace_files import (
                BocomAgentWorkspaceFiles,
            )
        except ImportError:  # pragma: no cover
            self.skipTest("bocomagent SDK 不可用")

        workspace = _FakeWorkspace()
        port = BocomAgentWorkspaceFiles()

        async def fake_get_k8s_workspace(**_kwargs):
            return workspace

        async def run() -> tuple[str | None, list[dict], bytes | None]:
            rel = await port.write_input(
                user_id="alice",
                agent_code="agent-1",
                session_id="s1",
                isolation="session",
                filename="a.txt",
                content=b"hello",
            )
            await workspace.backend.write_file("/workspace/outputs/report.md", b"ok")
            outputs = await port.list_outputs(
                user_id="alice",
                agent_code="agent-1",
                session_id="s1",
                isolation="session",
            )
            data = await port.read_output(
                user_id="alice",
                agent_code="agent-1",
                session_id="s1",
                isolation="session",
                filename="report.md",
            )
            return rel, outputs, data

        with patch(
            "bocomadp.adapters.bocomagent.workspace_files.get_k8s_workspace",
            side_effect=fake_get_k8s_workspace,
        ), patch(
            "bocomadp.adapters.bocomagent.workspace_files._configured_backend",
            return_value="k8s",
        ), patch.object(
            BocomAgentWorkspaceFiles, "enabled", return_value=True
        ):
            rel, outputs, data = asyncio.run(run())
        self.assertEqual(rel, "inputs/a.txt")
        self.assertEqual(workspace.backend.files["/workspace/inputs/a.txt"], b"hello")
        self.assertEqual(outputs, [{"name": "report.md", "size": 2}])
        self.assertEqual(data, b"ok")


if __name__ == "__main__":
    unittest.main()
