"""智能体版本应用服务：记录快照、按场景切换历史版本。

生产路径通过 PlatformRepository 在单事务内写身份、版本与场景绑定。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ..identity import parse_sdk_identity, validate_sdk_agent_id
from ..scenarios import UNSCOPED_SCENE
from ..storage import PlatformRepository
from .models import VersionError
from .models import next_version


def _with_display(item: dict[str, Any]) -> dict[str, Any]:
    """为版本记录补充对外组合标识。"""
    display = f"{item.get('agent_code', '')}@{item.get('version_no', '')}"
    return {**item, "version_display": display}


class AgentVersionServiceError(ValueError):
    """版本服务异常。"""


def _snapshot_from_package(
    package: Any, agent_code: str
) -> dict[str, Any] | None:
    """从 SDK 导出包中取完整 agent 快照（含 skills/tools/local_tools/config）。"""
    if not isinstance(package, dict):
        return None
    for item in package.get("agents") or []:
        if isinstance(item, dict) and item.get("agent_code") == agent_code:
            return dict(item)
    return None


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
            package = await self.client.export_agents([agent_code])
            snapshot = _snapshot_from_package(package, agent_code)
            if snapshot:
                config = snapshot
            await self.repository.upsert_identity(agent_code, sdk_agent_id, name)
            await self.repository.add_version(
                agent_code, version_no, scene_code, config, now=now
            )
            await self.repository.attach_package(agent_code, version_no, package)
            binding = await self.repository.bind_scene(
                scene_code, agent_code, version_no
            )
            await self.repository.commit()
        except Exception as exc:
            await self.repository.rollback()
            raise AgentVersionServiceError(f"登记智能体失败：{exc}") from exc
        return {
            **_with_display(binding),
            "sdk_agent_id": sdk_agent_id,
            "package": package,
        }

    async def record(
        self,
        agent_code: str,
        payload: dict[str, Any],
        *,
        scene_code: str,
        sdk_agent_id: str | None = None,
        name: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """记录配置更新版本，并导出完整配置包。"""
        versions = await self.repository.list_versions(agent_code)
        version_no = next_version(
            [str(item.get("version_no", "")) for item in versions], now=now
        )
        try:
            package = await self.client.export_agents([agent_code])
            snapshot = _snapshot_from_package(package, agent_code)
            if snapshot:
                payload = snapshot
            if sdk_agent_id:
                await self.repository.upsert_identity(
                    agent_code, validate_sdk_agent_id(sdk_agent_id), name
                )
            record = await self.repository.add_version(
                agent_code, version_no, scene_code, payload, now=now
            )
            await self.repository.attach_package(agent_code, version_no, package)
            await self.repository.bind_scene(scene_code, agent_code, version_no)
            await self.repository.commit()
        except Exception as exc:
            await self.repository.rollback()
            raise AgentVersionServiceError(f"记录版本失败：{exc}") from exc
        return {**_with_display(record), "package": package}

    async def record_sdk_state(
        self,
        agent_code: str,
        *,
        scene_code: str,
        now: datetime | None = None,
        for_publish: bool = False,
    ) -> dict[str, Any] | None:
        """读取 SDK 当前配置并落一个版本。

        未发布智能体处于调试阶段，不产生版本号；仅发布审批通过
        （``for_publish=True``）时创建首个正式版本，此后配置变更才追加
        开发态版本。场景码由调用方从 ELLM 凭证解析。
        """
        if not for_publish and not await self.published_version_no(agent_code):
            return None
        versions = await self.repository.list_versions(agent_code)
        profile = await self.client.get_agent(agent_code)
        item = profile.get("item") if isinstance(profile, dict) else None
        item = item if isinstance(item, dict) else profile if isinstance(profile, dict) else {}
        code, sdk_agent_id = parse_sdk_identity(profile, agent_code)
        if sdk_agent_id is None:
            raise AgentVersionServiceError(
                f"SDK 未返回合法 32 位标识：{agent_code}"
            )
        name = str(item.get("agentName") or code)
        if not versions:
            return await self.register(
                code, sdk_agent_id, name, scene_code=scene_code, now=now
            )
        return await self.record(
            code,
            dict(item),
            scene_code=scene_code,
            sdk_agent_id=sdk_agent_id,
            name=name,
            now=now,
        )

    @staticmethod
    def _profile_from_snapshot(item: dict[str, Any]) -> dict[str, Any]:
        """把导出包中的 agent 条目还原为 manage profile 更新载荷。"""
        fields = (
            "agent_name",
            "agent_type",
            "description",
            "model_name",
            "scene_code",
            "system_prompt",
            "status",
            "version",
            "is_default",
            "sort_order",
            "is_deleted",
        )
        payload = {key: item[key] for key in fields if key in item}
        if "local_tools" in item:
            payload["local_tools"] = item["local_tools"] or []
        if "hitl" in item:
            payload["hitl"] = item["hitl"]
        if "config_json" in item:
            payload["config"] = item["config_json"] or {}
        if "skills" in item:
            payload["skills"] = [
                entry.get("skill_code") if isinstance(entry, dict) else entry
                for entry in item["skills"] or []
            ]
        if "tools" in item:
            payload["tools"] = item["tools"] or []
        return payload

    async def publish_approved(
        self,
        agent_code: str,
        *,
        scene_code: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """发布审核通过：记录一个新版本并设为正式对外版本。

        历史版本只增不改，正式版本指针由本版本承担；之后开发列表切到
        其他版本时，正式版本指针不动，智能体自动进入调试态。
        """
        from ..products.credentials import resolve_agent_scene_code

        code = str(agent_code or "").strip()
        scene = str(scene_code or "").strip() or await resolve_agent_scene_code(code)
        version = await self.record_sdk_state(
            code, scene_code=scene, now=now, for_publish=True
        )
        if version is None:
            raise AgentVersionServiceError(f"发布审核未能记录版本：{code}")
        await self.repository.mark_version_published(code, version["version_no"])
        await self.repository.commit()
        return version

    async def published_version_no(self, agent_code: str) -> str:
        """该智能体当前的正式对外版本号；未发布返回空串。"""
        versions = await self.repository.list_versions(agent_code)
        published = [
            str(item.get("version_no") or "")
            for item in versions
            if item.get("published")
        ]
        return published[-1] if published else ""

    async def active_version_no(
        self, agent_code: str, scene_code: str = ""
    ) -> str:
        """该智能体当前 SDK 生效（开发态）版本号。"""
        versions = await self.repository.list_versions(agent_code)
        if scene_code:
            binding = await self.repository.get_binding(scene_code, agent_code)
            if binding is not None:
                return str(binding.get("version_no") or "")
        for binding in await self.repository.list_bindings():
            if str(binding.get("agent_code") or "") == agent_code:
                return str(binding.get("version_no") or "")
        return ""

    async def switch(
        self,
        scene_code: str,
        agent_code: str,
        version_no: str,
        *,
        publish: bool = False,
    ) -> dict[str, Any]:
        """按场景切换版本：快照写回同一 agent_code + 更新绑定。

        ``publish=True`` 仅用于运维管理切换正式对外版本；开发列表切换
        传 ``False``，只改开发态生效版本，不碰正式版本指针。
        """
        version = await self.repository.get_version(agent_code, version_no)
        if version is None:
            raise VersionError(f"version not found: {agent_code}@{version_no}")
        package = version.get("package")
        if not isinstance(package, dict):
            raise AgentVersionServiceError(
                f"版本快照缺失：{agent_code}@{version_no}"
            )
        agents = package.get("agents")
        snapshot = next(
            (
                item
                for item in agents or []
                if isinstance(item, dict) and item.get("agent_code") == agent_code
            ),
            None,
        )
        if snapshot is None:
            raise AgentVersionServiceError(
                f"版本快照未包含该 agent：{agent_code}@{version_no}"
            )
        try:
            await self.client.update_profile(
                agent_code, self._profile_from_snapshot(snapshot)
            )
            binding = await self.repository.bind_scene(
                scene_code, agent_code, version_no
            )
            if publish:
                await self.repository.mark_version_published(
                    agent_code, version_no
                )
            await self.repository.commit()
        except Exception as exc:
            await self.repository.rollback()
            raise AgentVersionServiceError(f"切换版本失败：{exc}") from exc
        return binding

    async def current(self, scene_code: str) -> list[dict[str, Any]]:
        """场景当前所有 agent 的生效绑定，每个 agent 独立一条。"""
        return await self.repository.get_bindings(scene_code)

    async def binding(
        self, scene_code: str, agent_code: str
    ) -> dict[str, Any] | None:
        return await self.repository.get_binding(scene_code, agent_code)

    async def list_versions(self, agent_code: str) -> list[dict[str, Any]]:
        versions = await self.repository.list_versions(agent_code)
        return [_with_display(item) for item in versions]

    async def list_scene_versions(self, scene_code: str) -> list[dict[str, Any]]:
        """场景版本与公开 agent 版本，按创建时间排序。

        公开 agent 不属于任何 ELLM 场景，但任意场景都可绑定其版本。
        """
        versions = await self.repository.list_all_versions()
        visible_scenes = {scene_code, UNSCOPED_SCENE}
        items = [
            item for item in versions if item.get("scene_code") in visible_scenes
        ]
        decorated = [_with_display(item) for item in items]
        return sorted(decorated, key=lambda item: str(item.get("created_at", "")))


async def record_agent_version(agent_code: str) -> dict[str, Any] | None:
    """按智能体归属场景补记一个当前 SDK 状态版本（配置变更统一入口）。"""
    from ..config import PlatformSettings, SdkAdapterSettings
    from ..products.credentials import resolve_agent_scene_code
    from ..sdk.manage_client import ManageClient
    from ..storage import new_repository

    settings = PlatformSettings.from_env()
    scene_code = await resolve_agent_scene_code(agent_code)
    service = AgentVersionService(
        ManageClient(SdkAdapterSettings.from_env()),
        new_repository(settings.storage_backend),
    )
    return await service.record_sdk_state(agent_code, scene_code=scene_code)


__all__ = [
    "AgentVersionService",
    "AgentVersionServiceError",
    "record_agent_version",
]
