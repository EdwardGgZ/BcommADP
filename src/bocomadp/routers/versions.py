"""智能体版本路由：版本列表与场景版本切换。"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field

from ..config import PlatformSettings, SdkAdapterSettings
from ..products.identity import platform_router
from ..sdk.manage_client import ManageClient
from ..storage import new_repository
from ..versions import (
    AgentVersionService,
    AgentVersionServiceError,
    VersionError,
)

router = platform_router(prefix="/platform/scenes", tags=["platform-versions"])


def _version_service() -> AgentVersionService:
    settings = PlatformSettings.from_env()
    return AgentVersionService(
        ManageClient(SdkAdapterSettings.from_env()),
        new_repository(settings.storage_backend),
    )


class VersionSwitchRequest(BaseModel):
    agent_code: str = Field(..., description="平台 agent_code")
    version_no: str = Field(..., description="目标版本号 vYYYYMMDD.N")
    publish: bool = Field(
        default=False,
        description="是否同时设为正式对外版本（仅运维管理使用）",
    )


@router.get("/{scene_code}/versions")
async def list_scene_versions(scene_code: str) -> dict[str, Any]:
    service = _version_service()
    bindings = await service.current(scene_code)
    if not bindings:
        raise HTTPException(status_code=404, detail="scene not registered")
    items = await service.list_scene_versions(scene_code)
    current = []
    for item in bindings:
        code = str(item.get("agent_code") or "")
        published_no = await service.published_version_no(code)
        current.append({
            **item,
            "published_version_no": published_no,
            "is_external_ready": published_no == str(item.get("version_no") or ""),
        })
    return {
        "items": items,
        "current": current,
    }


@router.post("/{scene_code}/version/switch")
async def switch_scene_version(
    scene_code: str, payload: VersionSwitchRequest
) -> dict[str, Any]:
    """切换场景使用的智能体版本；publish=True 仅用于运维管理切换正式版本。"""
    try:
        return await _version_service().switch(
            scene_code,
            payload.agent_code,
            payload.version_no,
            publish=payload.publish,
        )
    except (VersionError, AgentVersionServiceError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
