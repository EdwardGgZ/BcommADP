"""智能体版本路由：版本列表与场景版本切换。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..config import SdkAdapterSettings
from ..scenarios.registry import SceneRegistry
from ..sdk.manage_client import ManageClient
from ..versions import (
    AgentVersionService,
    AgentVersionServiceError,
    VersionError,
    VersionStore,
)

router = APIRouter(prefix="/platform/scenes", tags=["platform-versions"])

DEFAULT_REGISTRY = SceneRegistry()
DEFAULT_VERSION_STORE = VersionStore()


def _version_service() -> AgentVersionService:
    return AgentVersionService(
        ManageClient(SdkAdapterSettings.from_env()),
        DEFAULT_VERSION_STORE,
        DEFAULT_REGISTRY,
    )


class VersionSwitchRequest(BaseModel):
    agent_id: str = Field(..., description="平台 agent_id")
    version_no: str = Field(..., description="目标版本号 vYYYYMMDD.N")


@router.get("/{scene_code}/versions")
async def list_scene_versions(scene_code: str) -> dict[str, Any]:
    binding = DEFAULT_REGISTRY.get(scene_code)
    if binding is None:
        raise HTTPException(status_code=404, detail="scene not registered")
    items = _version_service().list_versions(binding["agent_id"])
    return {"items": items, "current": binding.get("version_no")}


@router.post("/{scene_code}/version/switch")
async def switch_scene_version(
    scene_code: str, payload: VersionSwitchRequest
) -> dict[str, Any]:
    """切换场景使用的智能体版本（只影响该场景）。"""
    try:
        return await _version_service().switch(
            scene_code, payload.agent_id, payload.version_no
        )
    except (VersionError, AgentVersionServiceError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
