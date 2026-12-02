"""智能体版本应用服务：记录快照、按场景切换历史版本。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ..scenarios.registry import SceneRegistry
from ..sdk.manage_client import ManageClient
from .models import VersionError
from .store import VersionStore


class AgentVersionServiceError(ValueError):
    """版本服务异常。"""


class AgentVersionService:
    """把 SDK 原地覆盖包装为平台侧可回滚的版本管理。"""

    def __init__(
        self,
        client: ManageClient,
        store: VersionStore,
        registry: SceneRegistry,
    ) -> None:
        self.client = client
        self.store = store
        self.registry = registry

    async def record(
        self,
        agent_id: str,
        payload: dict[str, Any],
        *,
        scene_code: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """记录配置更新版本，并导出完整配置包。"""
        record = self.store.add(agent_id, payload, scene_code=scene_code, now=now)
        try:
            package = await self.client.export_agents([agent_id])
        except Exception as exc:  # pragma: no cover - 依赖 SDK 运行
            raise AgentVersionServiceError(f"导出版本快照失败：{exc}") from exc
        self.store.attach_package(agent_id, record["version_no"], package)
        self.registry.update(
            scene_code,
            {
                "scene_code": scene_code,
                "agent_id": agent_id,
                "version_no": record["version_no"],
            },
        )
        return {**record, "package": package}

    async def switch(
        self, scene_code: str, agent_id: str, version_no: str
    ) -> dict[str, Any]:
        """按场景切换版本：导入快照包 + 更新绑定。"""
        version = self.store.get_version(agent_id, version_no)
        package = version.get("package")
        if not isinstance(package, dict):
            raise AgentVersionServiceError(
                f"版本快照缺失：{agent_id}@{version_no}"
            )
        try:
            await self.client.import_agents(package)
        except Exception as exc:  # pragma: no cover - 依赖 SDK 运行
            raise AgentVersionServiceError(f"导入版本快照失败：{exc}") from exc
        return self.registry.update(
            scene_code,
            {"scene_code": scene_code, "agent_id": agent_id, "version_no": version_no},
        )

    def current(self, scene_code: str) -> dict[str, Any] | None:
        return self.registry.get(scene_code)

    def list_versions(self, agent_id: str) -> list[dict[str, Any]]:
        return self.store.list_versions(agent_id)


__all__ = ["AgentVersionService", "AgentVersionServiceError", "VersionError"]
