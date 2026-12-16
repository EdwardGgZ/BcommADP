"""``WorkspaceFilesPort`` 的 bocomagent 实现。

按平台配置的 Workspace 后端承接附件入箱与产物清单/下载：

- ``local``（本地联调）：复用 SDK ``derive_workdir`` 的本地目录推导；
- ``k8s``（生产沙箱）：通过 ``K8sWorkspaceManager`` 定位会话沙箱，读写
  走沙箱后端 ``write_file`` / ``list_dir`` / ``read_file``；
- ``opentrek_http``：产物清单与下载由 SDK 原生会话文件路由承接，本端口
  不参与。
"""

from __future__ import annotations

import os
from pathlib import Path

from .workspace_k8s import get_k8s_workspace


def _configured_backend() -> str:
    return (os.getenv("WORKSPACE_BACKEND", "k8s") or "k8s").strip().lower()


class BocomAgentWorkspaceFiles:
    """Workspace 文件读写门面（本地目录 / K8s 沙箱）。"""

    def enabled(self) -> bool:
        from bocomagent.common.config import settings

        return bool(settings.WORKSPACE_ENABLED)

    def _workdir(
        self, *, user_id: str, agent_code: str, session_id: str, isolation: str
    ) -> Path:
        from bocomagent.common.config import settings
        from bocomagent.workspace_runtime.context import WorkspaceContext
        from bocomagent.workspace_runtime.isolation import derive_workdir

        ctx = WorkspaceContext(
            user_id=user_id or "anonymous",
            session_id=session_id,
            agent_code=agent_code or "",
        )
        return Path(derive_workdir(settings.WORKSPACE_BASEDIR, ctx, isolation))

    async def write_input(
        self,
        *,
        user_id: str,
        agent_code: str,
        session_id: str,
        isolation: str,
        filename: str,
        content: bytes,
    ) -> str | None:
        if not self.enabled() or not session_id:
            return None
        backend_name = _configured_backend()
        if backend_name not in ("local", "docker", "e2b", "k8s"):
            return None
        if backend_name == "k8s":
            workspace = await get_k8s_workspace(
                user_id=user_id,
                agent_code=agent_code,
                session_id=session_id,
                isolation=isolation,
            )
            workdir = str(getattr(workspace, "workdir", "/workspace"))
            backend = workspace.get_backend()
            target = f"{workdir}/inputs/{filename}"
            await backend.write_file(target, content)
            return f"inputs/{filename}"
        directory = self._workdir(
            user_id=user_id,
            agent_code=agent_code,
            session_id=session_id,
            isolation=isolation,
        ) / "inputs"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / filename).write_bytes(content)
        return f"inputs/{filename}"

    async def list_outputs(
        self,
        *,
        user_id: str,
        agent_code: str,
        session_id: str,
        isolation: str,
    ) -> list[dict]:
        if not self.enabled() or not session_id:
            return []
        backend_name = _configured_backend()
        if backend_name not in ("local", "docker", "e2b", "k8s"):
            return []
        if backend_name == "k8s":
            workspace = await get_k8s_workspace(
                user_id=user_id,
                agent_code=agent_code,
                session_id=session_id,
                isolation=isolation,
            )
            workdir = str(getattr(workspace, "workdir", "/workspace"))
            backend = workspace.get_backend()
            output_dir = f"{workdir}/outputs"
            try:
                names = await backend.list_dir(output_dir)
            except Exception:  # noqa: BLE001 - 产物目录尚未创建视为空
                return []
            items: list[dict] = []
            for raw in sorted(names):
                name = str(raw).rstrip("/").rsplit("/", 1)[-1]
                if not name:
                    continue
                entry = await backend.stat(f"{output_dir}/{name}")
                items.append(
                    {"name": name, "size": int(getattr(entry, "size", 0) or 0)}
                )
            return items
        directory = self._workdir(
            user_id=user_id,
            agent_code=agent_code,
            session_id=session_id,
            isolation=isolation,
        ) / "outputs"
        if not directory.exists():
            return []
        return [
            {"name": path.name, "size": path.stat().st_size}
            for path in sorted(directory.iterdir())
            if path.is_file()
        ]

    async def read_output(
        self,
        *,
        user_id: str,
        agent_code: str,
        session_id: str,
        isolation: str,
        filename: str,
    ) -> bytes | None:
        if not self.enabled() or not session_id:
            return None
        backend_name = _configured_backend()
        if backend_name not in ("local", "docker", "e2b", "k8s"):
            return None
        if backend_name == "k8s":
            workspace = await get_k8s_workspace(
                user_id=user_id,
                agent_code=agent_code,
                session_id=session_id,
                isolation=isolation,
            )
            workdir = str(getattr(workspace, "workdir", "/workspace"))
            backend = workspace.get_backend()
            target = f"{workdir}/outputs/{filename}"
            if not await backend.file_exists(target):
                return None
            return await backend.read_file(target)
        target = (
            self._workdir(
                user_id=user_id,
                agent_code=agent_code,
                session_id=session_id,
                isolation=isolation,
            )
            / "outputs"
            / filename
        )
        if not target.is_file():
            return None
        return target.read_bytes()
