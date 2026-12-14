"""平台管理端 Agent 路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from ..config import PlatformSettings, SdkAdapterSettings
from ..ids import normalize_agent_id
from ..products.credentials import resolve_agent_scene_code
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError
from ..storage import new_repository
from ..versions import AgentVersionService, AgentVersionServiceError

router = APIRouter(prefix="/platform/agents", tags=["platform-agents"])


def _service() -> AgentService:
    return AgentService(ManageClient(SdkAdapterSettings.from_env()))


def _version_service() -> AgentVersionService:
    settings = PlatformSettings.from_env()
    return AgentVersionService(
        ManageClient(SdkAdapterSettings.from_env()),
        new_repository(settings.storage_backend),
    )


def _as_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ManageClientError):
        return HTTPException(status_code=502, detail=exc.detail)
    if isinstance(exc, AgentServiceError):
        return HTTPException(status_code=400, detail=str(exc))
    raise exc


@router.get("")
async def list_agents(
    limit: int = 100,
    offset: int = 0,
    keyword: str | None = None,
) -> dict[str, Any]:
    try:
        return await _service().list_agents(
            limit=limit, offset=offset, keyword=keyword
        )
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc


@router.get("/{agent_id}")
async def get_agent(agent_id: str) -> dict[str, Any]:
    try:
        return await _service().get_agent(agent_id)
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc


@router.post("/{agent_id}")
async def create_agent(
    agent_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    try:
        return await _service().create_agent(agent_id, payload)
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc


@router.put("/{agent_id}")
async def update_agent(
    agent_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    try:
        return await _service().update_agent(agent_id, payload)
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc


@router.post("/{agent_id}/version/record")
async def record_agent_version(agent_id: str) -> dict[str, Any]:
    """配置更新后按 ELLM 场景码记录版本；未绑定场景码时不记录。"""
    agent_code = normalize_agent_id(agent_id)
    scene_code = await resolve_agent_scene_code(agent_code)
    if not scene_code:
        return {"recorded": False, "reason": "scene_code_not_bound"}
    try:
        version = await _version_service().record_sdk_state(
            agent_code, scene_code=scene_code
        )
    except AgentVersionServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "recorded": True,
        "version_no": version["version_no"] if version else None,
    }


@router.delete("/{agent_id}")
async def delete_agent(agent_id: str) -> Any:
    try:
        return await _service().delete_agent(agent_id)
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc


@router.post("/{source_agent_id}/copy/{new_agent_id}")
async def copy_agent(
    source_agent_id: str,
    new_agent_id: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        return await _service().copy_agent(
            source_agent_id, new_agent_id, payload or {}
        )
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc
