"""平台管理端 Agent 路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from ..config import SdkAdapterSettings
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError

router = APIRouter(prefix="/platform/agents", tags=["platform-agents"])


def _service() -> AgentService:
    return AgentService(ManageClient(SdkAdapterSettings.from_env()))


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
