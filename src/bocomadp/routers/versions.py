"""智能体版本路由：版本列表与场景版本切换。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..config import PlatformSettings, SdkAdapterSettings
from ..sdk.manage_client import ManageClient
from ..storage import new_repository
from ..versions import (
    AgentVersionService,
    AgentVersionServiceError,
    VersionError,
)

router = APIRouter(prefix="/platform/scenes", tags=["platform-versions"])


def _version_service() -> AgentVersionService:
    settings = PlatformSettings.from_env()
    return AgentVersionService(
        ManageClient(SdkAdapterSettings.from_env()),
        new_repository(settings.storage_backend),
    )


class VersionSwitchRequest(BaseModel):
    agent_code: str = Field(..., description="平台 agent_code")
    version_no: str = Field(..., description="目标版本号 vYYYYMMDD.N")


@router.get("/{scene_code}/versions")
async def list_scene_versions(scene_code: str) -> dict[str, Any]:
    service = _version_service()
    binding = await service.current(scene_code)
    if binding is None:
        raise HTTPException(status_code=404, detail="scene not registered")
    items = await service.list_versions(binding["agent_code"])
    return {"items": items, "current": binding.get("version_no")}


@router.post("/{scene_code}/version/switch")
async def switch_scene_version(
    scene_code: str, payload: VersionSwitchRequest
) -> dict[str, Any]:
    """切换场景使用的智能体版本（只影响该场景）。"""
    try:
        return await _version_service().switch(
            scene_code, payload.agent_code, payload.version_no
        )
    except (VersionError, AgentVersionServiceError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
