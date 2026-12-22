"""``WorkspaceFilesPort`` 的 bocomagent 实现。

平台只支持隔离沙箱后端（``k8s`` / ``local_docker``），附件入箱与产物清单
统一经会话沙箱的 backend 读写；SDK 原生会话文件路由（opentrek 系）由
``operations`` 自行承接，本端口不参与。
"""

from __future__ import annotations

import os

from .workspace_k8s import _ADAPTER_BACKENDS, get_k8s_workspace


def _configured_backend() -> str:
    return (os.getenv("WORKSPACE_BACKEND", "k8s") or "k8s").strip().lower()


def _sandbox_backend() -> str | None:
    """返回当前生效的沙箱后端；非沙箱后端返回 None 由调用方跳过。"""
    backend = _configured_backend()
    return backend if backend in _ADAPTER_BACKENDS else None


class BocomAgentWorkspaceFiles:
    """Workspace 文件读写门面（会话沙箱）。"""

    def enabled(self) -> bool:
        from bocomagent.common.config import settings

        return bool(settings.WORKSPACE_ENABLED)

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
        if _sandbox_backend() is None:
            return None
        workspace = await get_k8s_workspace(
            user_id=user_id,
            agent_code=agent_code,
            session_id=session_id,
        )
        workdir = str(getattr(workspace, "workdir", "/workspace"))
        backend = workspace.get_backend()
        target = f"{workdir}/inputs/{filename}"
        await backend.write_file(target, content)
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
        if _sandbox_backend() is None:
            return []
        workspace = await get_k8s_workspace(
            user_id=user_id,
            agent_code=agent_code,
            session_id=session_id,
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
        if _sandbox_backend() is None:
            return None
        workspace = await get_k8s_workspace(
            user_id=user_id,
            agent_code=agent_code,
            session_id=session_id,
        )
        workdir = str(getattr(workspace, "workdir", "/workspace"))
        backend = workspace.get_backend()
        target = f"{workdir}/outputs/{filename}"
        if not await backend.file_exists(target):
            return None
        return await backend.read_file(target)
