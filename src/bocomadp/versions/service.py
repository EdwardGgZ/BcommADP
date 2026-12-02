"""智能体版本应用服务：记录快照、按场景切换历史版本。

生产路径通过 PlatformRepository 在单事务内写身份、版本与场景绑定。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ..identity import validate_sdk_agent_id
from ..storage import PlatformRepository
from .models import VersionError
from .models import next_version


class AgentVersionServiceError(ValueError):
    """版本服务异常。"""


class AgentVersionService:
    """把 SDK 原地覆盖包装为平台侧可回滚的版本管理。"""

    def __init__(self, client: Any, repository: PlatformRepository) -> None:
        self.client = client
        self.repository = repository

    async def register(
        self,
        agent_code: str,
        sdk_agent_id: str,
        name: str,
        *,
        scene_code: str,
        payload: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """首次登记：身份映射 + 首版本 + 场景绑定，单事务提交。"""
        validate_sdk_agent_id(sdk_agent_id)
        versions = await self.repository.list_versions(agent_code)
        version_no = next_version(
            [str(item.get("version_no", "")) for item in versions], now=now
        )
        config = payload or {"agent_code": agent_code, "name": name}
        try:
            await self.repository.upsert_identity(agent_code, sdk_agent_id, name)
            await self.repository.add_version(
                agent_code, version_no, scene_code, config, now=now
            )
            binding = await self.repository.bind_scene(
                scene_code, agent_code, version_no
            )
            await self.repository.commit()
        except Exception as exc:
            await self.repository.rollback()
            raise AgentVersionServiceError(f"登记智能体失败：{exc}") from exc
        return {**binding, "sdk_agent_id": sdk_agent_id}

    async def record(
        self,
        agent_code: str,
        payload: dict[str, Any],
        *,
        scene_code: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """记录配置更新版本，并导出完整配置包。"""
        versions = await self.repository.list_versions(agent_code)
        version_no = next_version(
            [str(item.get("version_no", "")) for item in versions], now=now
        )
        try:
            record = await self.repository.add_version(
                agent_code, version_no, scene_code, payload, now=now
            )
            package = await self.client.export_agents([agent_code])
            await self.repository.attach_package(agent_code, version_no, package)
            await self.repository.bind_scene(scene_code, agent_code, version_no)
            await self.repository.commit()
        except Exception as exc:
            await self.repository.rollback()
            raise AgentVersionServiceError(f"记录版本失败：{exc}") from exc
        return {**record, "package": package}

    async def switch(
        self, scene_code: str, agent_code: str, version_no: str
    ) -> dict[str, Any]:
        """按场景切换版本：导入快照包 + 更新绑定。"""
        version = await self.repository.get_version(agent_code, version_no)
        if version is None:
            raise VersionError(f"version not found: {agent_code}@{version_no}")
        package = version.get("package")
        if not isinstance(package, dict):
            raise AgentVersionServiceError(
                f"版本快照缺失：{agent_code}@{version_no}"
            )
        try:
            await self.client.import_agents(package)
            binding = await self.repository.bind_scene(
                scene_code, agent_code, version_no
            )
            await self.repository.commit()
        except Exception as exc:
            await self.repository.rollback()
            raise AgentVersionServiceError(f"切换版本失败：{exc}") from exc
        return binding

    async def current(self, scene_code: str) -> dict[str, Any] | None:
        return await self.repository.get_binding(scene_code)

    async def list_versions(self, agent_code: str) -> list[dict[str, Any]]:
        return await self.repository.list_versions(agent_code)


__all__ = ["AgentVersionService", "AgentVersionServiceError"]
