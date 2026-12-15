"""平台管理端 Agent 路由。"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from ..config import PlatformSettings, SdkAdapterSettings
from ..identity import InvalidAgentCodeError
from ..ids import normalize_agent_code
from ..products.credentials import (
    bind_scene,
    resolve_agent_scene_code,
)
from ..products.identity import current_user
from ..products.market import attach_publish_state, delete_agent_with_review
from ..products.orchestration import OrchestrationError, OrchestrationService
from ..scenarios import (
    NamingError,
    UNSCOPED_SCENE,
    generated_agent_code,
    normalize_scene_code,
)
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError
from ..storage import new_repository
from ..versions import AgentVersionService, AgentVersionServiceError

router = APIRouter(prefix="/platform/agents", tags=["platform-agents"])

logger = logging.getLogger("bocomadp.agent_routes")


def _service() -> AgentService:
    return AgentService(ManageClient(SdkAdapterSettings.from_env()))


def _orchestration_service() -> OrchestrationService:
    return OrchestrationService(ManageClient(SdkAdapterSettings.from_env()))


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


def _scene_code(payload: dict[str, Any]) -> str:
    try:
        return normalize_scene_code(payload.get("scene_code"))
    except NamingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _agent_code(value: object) -> str:
    try:
        return normalize_agent_code(value)
    except InvalidAgentCodeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _operator(request: Request) -> str | None:
    """当前操作人：创建/复制时透传给 SDK 作为 created_by，供发布 owner 校验。"""
    return current_user(request, fallback="") or None


def _sdk_payload(payload: dict[str, Any], scene_code: str) -> dict[str, Any]:
    """把统一场景码写入 SDK 载荷；无场景时清空，避免落到全局 ELLM 场景。"""
    body = dict(payload)
    body["scene_code"] = "" if scene_code == UNSCOPED_SCENE else scene_code
    return body


@router.get("")
async def list_agents(
    limit: int = 100,
    offset: int = 0,
    keyword: str | None = None,
) -> dict[str, Any]:
    try:
        result = await _service().list_agents(
            limit=limit, offset=offset, keyword=keyword
        )
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc
    items = result.get("items", [])
    try:
        member_index = await _orchestration_service().member_index()
    except (ManageClientError, OrchestrationError) as exc:
        logger.warning("读取编排引用失败，跳过成员标记: %s", exc)
        member_index = {}
    for item in items:
        refs = member_index.get(str(item.get("agent_code") or ""), [])
        item["is_orchestration_member"] = bool(refs)
        item["orchestration_intents"] = refs
    await attach_publish_state(items)
    return result


@router.get("/availability")
async def check_agent_code(agent_code: str) -> dict[str, Any]:
    """校验 agent_code 是否可用：格式合法且 SDK 内不存在同名智能体。"""
    code = _agent_code(agent_code)
    try:
        await _service().get_agent(code)
    except ManageClientError as exc:
        if exc.status_code == 404:
            return {"agent_code": code, "available": True}
        raise _as_http_error(exc) from exc
    except AgentServiceError as exc:
        raise _as_http_error(exc) from exc
    return {"agent_code": code, "available": False}


@router.get("/{agent_code}")
async def get_agent(agent_code: str) -> dict[str, Any]:
    try:
        result = await _service().get_agent(agent_code)
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc
    await attach_publish_state([result])
    return result


@router.get("/{agent_code}/scene")
async def get_agent_scene(agent_code: str) -> dict[str, str]:
    """返回智能体归属场景码；未绑定 ELLM 凭证时归公开作用域。"""
    agent_code = _agent_code(agent_code)
    return {
        "agent_code": agent_code,
        "scene_code": await resolve_agent_scene_code(agent_code),
    }


async def _after_create(agent_code: str, scene_code: str) -> None:
    """创建/复制成功后的平台侧收尾：场景凭证绑定与首版本记录。"""
    if scene_code != UNSCOPED_SCENE:
        await bind_scene(agent_code, scene_code)
    try:
        await _version_service().record_sdk_state(
            agent_code, scene_code=scene_code
        )
    except AgentVersionServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("")
async def create_agent_with_generated_code(
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    """创建智能体；未指定 agent_code 时由平台统一生成。

    生成规则见 ``scenarios.naming.generated_agent_code``；显式传入的
    ``agent_code`` 原样使用，供需要固定身份的调用方复用。
    """
    operator = _operator(request)
    scene_code = _scene_code(payload)
    explicit = str(payload.get("agent_code") or "").strip()
    if explicit:
        agent_code = _agent_code(explicit)
        return await _create_agent(agent_code, payload, scene_code, operator=operator)

    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")

    body = _sdk_payload(payload, scene_code)
    body.pop("agent_code", None)
    for attempt in range(3):
        agent_code = generated_agent_code(name, scene_code)
        try:
            result = await _service().create_agent(agent_code, body, operator=operator)
        except ManageClientError as exc:
            if exc.status_code == 409:
                continue
            raise _as_http_error(exc) from exc
        except AgentServiceError as exc:
            raise _as_http_error(exc) from exc
        await _after_create(agent_code, scene_code)
        return result
    raise HTTPException(status_code=409, detail="agent_code 生成冲突，请重试")


@router.post("/{agent_code}")
async def create_agent(
    agent_code: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    agent_code = _agent_code(agent_code)
    return await _create_agent(
        agent_code, payload, _scene_code(payload), operator=_operator(request)
    )


async def _create_agent(
    agent_code: str,
    payload: dict[str, Any],
    scene_code: str,
    *,
    operator: str | None = None,
) -> dict[str, Any]:
    body = _sdk_payload(payload, scene_code)
    body.pop("agent_code", None)
    try:
        result = await _service().create_agent(agent_code, body, operator=operator)
    except ManageClientError as exc:
        if exc.status_code == 409:
            raise HTTPException(
                status_code=409, detail=f"agent_code 已存在：{agent_code}"
            ) from exc
        raise _as_http_error(exc) from exc
    except AgentServiceError as exc:
        raise _as_http_error(exc) from exc
    await _after_create(agent_code, scene_code)
    return result


@router.put("/{agent_code}")
async def update_agent(
    agent_code: str, payload: dict[str, Any]
) -> dict[str, Any]:
    try:
        return await _service().update_agent(agent_code, payload)
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc


@router.post("/{agent_code}/version/record")
async def record_agent_version(agent_code: str) -> dict[str, Any]:
    """配置更新后按归属场景码记录版本；未绑定 ELLM 凭证则归公开作用域。"""
    agent_code = _agent_code(agent_code)
    scene_code = await resolve_agent_scene_code(agent_code)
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


@router.delete("/{agent_code}", status_code=204)
async def delete_agent(agent_code: str, request: Request) -> None:
    """删除智能体：已上架转删除审批，未上架直接真删（对齐原平台）。"""
    await delete_agent_with_review(agent_code, operator=_operator(request) or "")


@router.post("/{source_agent_code}/copy")
async def copy_agent_with_generated_code(
    source_agent_code: str,
    request: Request,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """复制为新智能体；未显式指定 agent_code 时由平台按名称与目标场景生成。"""
    operator = _operator(request)
    body = payload or {}
    scene_code = _scene_code(body)
    name = str(body.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")

    overrides = _sdk_payload(body, scene_code)
    overrides.pop("agent_code", None)
    explicit = str(body.get("agent_code") or "").strip()
    if explicit:
        new_code = _agent_code(explicit)
        return await _copy_agent(
            source_agent_code, new_code, overrides, scene_code, operator=operator
        )

    for attempt in range(3):
        new_code = generated_agent_code(name, scene_code)
        try:
            result = await _copy_agent(
                source_agent_code, new_code, overrides, scene_code, operator=operator
            )
        except HTTPException as exc:
            if exc.status_code == 409 and attempt < 2:
                continue
            raise
        return result
    raise HTTPException(status_code=409, detail="agent_code 生成冲突，请重试")


async def _copy_agent(
    source_agent_code: str,
    new_agent_code: str,
    overrides: dict[str, Any],
    scene_code: str,
    *,
    operator: str | None = None,
) -> dict[str, Any]:
    try:
        result = await _service().copy_agent(
            source_agent_code, new_agent_code, overrides, operator=operator
        )
    except ManageClientError as exc:
        if exc.status_code == 409:
            raise HTTPException(
                status_code=409, detail=f"agent_code 已存在：{new_agent_code}"
            ) from exc
        raise _as_http_error(exc) from exc
    except AgentServiceError as exc:
        raise _as_http_error(exc) from exc
    await _after_create(new_agent_code, scene_code)
    return result


@router.post("/{source_agent_code}/copy/{new_agent_code}")
async def copy_agent(
    source_agent_code: str,
    new_agent_code: str,
    request: Request,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """复制智能体；携带 scene_code 时归入该场景并起一条全新版本线。

    副本是新身份，版本从 vYYYYMMDD.1 重新起算；原智能体及其历史不受影响。
    未携带 scene_code 时副本归无归属作用域，任意场景均可绑定其版本。
    """
    body = payload or {}
    scene_code = _scene_code(body)
    new_code = _agent_code(new_agent_code)
    overrides = _sdk_payload(body, scene_code)
    overrides.pop("agent_code", None)
    return await _copy_agent(
        source_agent_code,
        new_code,
        overrides,
        scene_code,
        operator=_operator(request),
    )
