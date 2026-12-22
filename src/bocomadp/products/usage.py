"""平台侧并发限额与用量统计（SDK 无此能力，借鉴原平台）。

并发限额是平台运营配置（仅审批人/管理员可管理）；用量记录由平台在会话
生命周期中累计，读取按 owner 隔离：审批人看全量，普通用户只看本人数据。
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..adapters.bocomagent.concurrency import concurrency_config
from ..sdk.manage_client import ManageClient, ManageClientError
from .identity import current_user, platform_router, require_operator
from .ownership import (
    OwnershipError,
    require_record_access,
    request_scope,
    visible_owner,
)
from .store import get_product_repository, new_id, now_iso

router = platform_router(prefix="/api", tags=["platform-usage"])
USAGE = "usage_records"


def _normalize_target(target_type: str, target_code: str) -> tuple[str, str]:
    from ..adapters.bocomagent.concurrency.concurrency_target import normalize_target

    try:
        return normalize_target(target_type, target_code)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _view(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "agent_code": record.get("agent_code", ""),
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        **(record.get("payload") or {}),
    }


def _http_ownership_error(exc: OwnershipError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


# ── 并发限额（审批人/管理员管理，按 agent | orchestration 目标）──

class ConcurrencyLimitPayload(BaseModel):
    """场景容器配额负载：允许部分字段，未提供字段保留现有值。

    ``scene_code`` 是归属校验维度（可选）：提供时须与目标真实场景一致。
    未提供时由后端按目标解析落库，避免重复真源。
    """

    model_config = ConfigDict(extra="forbid")

    containers: int | None = Field(default=None, ge=0)
    scene_code: str | None = Field(default=None, max_length=100)


class ConcurrencySettingsPayload(BaseModel):
    """平台级并发配置负载：调试池配额/单用户防刷。

    容器总上限是服务启动时的物理容器数，只读，不在此接口修改。
    """

    model_config = ConfigDict(extra="forbid")

    debug_containers: int | None = Field(default=None, ge=0)
    per_user_sessions: int | None = Field(default=None, ge=0)


async def _require_target_exists(target_type: str, target_code: str) -> str:
    """校验并发目标存在并返回其归属场景码，避免为不存在目标落脏配置。"""
    from ..config import SdkAdapterSettings
    from ..scenarios import UNSCOPED_SCENE
    from ..services.agent_service import AgentService, AgentServiceError
    from .credentials import resolve_agent_scene_code
    from .orchestration import OrchestrationError, OrchestrationService

    from .market import is_agent_published

    client = ManageClient(SdkAdapterSettings.from_env())
    try:
        if target_type == "agent":
            await AgentService(client).get_agent(target_code)
            if not await is_agent_published(target_code):
                raise HTTPException(
                    status_code=403,
                    detail="仅已发布智能体可配置并发上限",
                )
            scene = await resolve_agent_scene_code(target_code)
        else:
            service = OrchestrationService(client)
            view = await service.get_orchestration(target_code, include_all=True)
            if int(view.get("status", 1) or 0) == 0:
                raise HTTPException(
                    status_code=403,
                    detail="仅启用中的编排可配置并发上限",
                )
            scene = await service.scene_of(target_code)
    except ManageClientError as exc:
        if exc.status_code == 404:
            raise HTTPException(
                status_code=404,
                detail=f"并发目标不存在：{target_type}/{target_code}",
            ) from exc
        raise HTTPException(
            status_code=502,
            detail=f"并发目标校验失败：{exc.detail}",
        ) from exc
    except (AgentServiceError, OrchestrationError) as exc:
        raise HTTPException(
            status_code=404,
            detail=f"并发目标不存在：{target_type}/{target_code}",
        ) from exc
    return scene or UNSCOPED_SCENE


@router.get("/concurrency-settings")
async def get_concurrency_settings(request: Request) -> dict[str, Any]:
    await require_operator(request)
    return await concurrency_config.get_global_limits()


@router.put("/concurrency-settings")
async def set_concurrency_settings(
    payload: ConcurrencySettingsPayload, request: Request
) -> dict[str, Any]:
    operator = await require_operator(request)
    try:
        return await concurrency_config.save_global_limits(
            payload.model_dump(exclude_none=True), operator=operator
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/concurrency-limits")
async def list_concurrency_limits(request: Request) -> dict[str, Any]:
    await require_operator(request)
    items = await concurrency_config.list_concurrency()
    return {"items": items, "total": len(items)}


@router.get("/concurrency-limits/{target_type}/{target_code}")
async def get_concurrency_limit(
    target_type: str, target_code: str, request: Request
) -> dict[str, Any]:
    await require_operator(request)
    normalized_type, code = _normalize_target(target_type, target_code)
    return await concurrency_config.get_concurrency(
        code, target_type=normalized_type
    )


@router.put("/concurrency-limits/{target_type}/{target_code}")
async def set_concurrency_limit(
    target_type: str,
    target_code: str,
    payload: ConcurrencyLimitPayload,
    request: Request,
) -> dict[str, Any]:
    operator = await require_operator(request)
    normalized_type, code = _normalize_target(target_type, target_code)
    target_scene = await _require_target_exists(normalized_type, code)
    data = payload.model_dump(exclude_unset=True, exclude_none=True)
    requested_scene = data.pop("scene_code", None)
    if requested_scene and requested_scene != target_scene:
        raise HTTPException(
            status_code=422,
            detail=f"场景码与目标归属不一致：目标属于 {target_scene}，收到 {requested_scene}",
        )
    try:
        return await concurrency_config.save_concurrency(
            code,
            data,
            operator=operator,
            target_type=normalized_type,
            scene_code=target_scene,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete(
    "/concurrency-limits/{target_type}/{target_code}", status_code=204
)
async def delete_concurrency_limit(
    target_type: str, target_code: str, request: Request
) -> None:
    await require_operator(request)
    normalized_type, code = _normalize_target(target_type, target_code)
    await concurrency_config.delete_concurrency(
        code, target_type=normalized_type
    )


# ── 用量统计（按 owner 隔离）──────────────────────────────────

@router.post("/sessions/usage", status_code=201)
async def record_usage(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    operator = current_user(request)
    data = {**payload, "user_id": operator}
    record = {
        "id": new_id(),
        "user_id": operator,
        "agent_code": str(data.get("agent_code") or ""),
        "payload": data,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(USAGE, record)
    return _view(record)


@router.put("/sessions/usage")
async def update_usage(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    usage_id = str(payload.get("id") or "")
    operator = current_user(request)
    repo = get_product_repository()
    record = await repo.get(USAGE, usage_id)
    try:
        await require_record_access(
            record, operator, resource="用量记录", code=usage_id
        )
    except OwnershipError as exc:
        raise _http_ownership_error(exc) from exc
    data = {**payload, "user_id": operator}
    updated = await repo.update(USAGE, usage_id, {"payload": data})
    if updated is None:
        raise HTTPException(status_code=404, detail="usage record not found")
    return _view(updated)


@router.get("/sessions/{session_id}/usage")
async def get_session_usage(session_id: str, request: Request) -> dict[str, Any]:
    operator, all_access = await request_scope(request)
    records = await get_product_repository().list(
        USAGE, filters=None if all_access else {"user_id": operator}
    )
    matched = [
        r
        for r in records
        if (r.get("payload") or {}).get("session_id") == session_id
    ]
    if not matched:
        return {"session_id": session_id, "total_tokens": 0, "calls": 0}
    totals = {"session_id": session_id, "total_tokens": 0, "calls": len(matched)}
    for record in matched:
        totals["total_tokens"] += int((record.get("payload") or {}).get("tokens", 0))
    return totals


@router.get("/sessions/usage/agents")
async def usage_by_agents(request: Request) -> dict[str, Any]:
    owner = await visible_owner(current_user(request))
    records = await get_product_repository().list(
        USAGE, filters=None if owner is None else {"user_id": owner}
    )
    totals: dict[str, dict[str, int]] = {}
    for record in records:
        agent = record.get("agent_code") or ""
        entry = totals.setdefault(agent, {"tokens": 0, "calls": 0})
        entry["tokens"] += int((record.get("payload") or {}).get("tokens", 0))
        entry["calls"] += 1
    return {
        "items": [
            {"agent_code": agent, "tokens": v["tokens"], "calls": v["calls"]}
            for agent, v in totals.items()
        ],
        "total": len(totals),
    }


@router.get("/sessions/usage/history")
async def usage_history(
    request: Request,
    agent_code: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    owner = await visible_owner(current_user(request))
    filters: dict[str, Any] = {}
    if owner is not None:
        filters["user_id"] = owner
    if agent_code:
        filters["agent_code"] = agent_code
    records = await get_product_repository().list(
        USAGE, filters=filters or None
    )
    return {
        "items": [_view(r) for r in records[offset:offset + limit]],
        "total": len(records),
    }


@router.get("/sessions/limit")
async def sessions_limit() -> dict[str, Any]:
    return {"limit": 100, "used": 0, "remaining": 100}


@router.get("/agent-sessions")
async def list_agent_sessions(
    request: Request,
    agent_code: str = "",
    limit: int = 10,
    offset: int = 0,
) -> dict[str, Any]:
    """按当前用户与智能体列出历史会话（智能体市场"对话过的智能体"入口）。

    SDK 原生 ``GET /api/sessions`` 只按用户归属过滤，不区分智能体；本端点
    以调用方身份透传读取该用户会话后按 ``agentCode`` 过滤并分页。路径独立于
    SDK 的 ``/sessions/{id}``，避免被其通配路由吞掉。身份由 SDK 网关从
    ``guwp-token`` 解析，与会话所属 userCode 天然一致。
    """
    agent = agent_code.strip()
    try:
        sessions = await ManageClient().list_sdk_sessions_for_user(
            dict(request.headers), limit=1000
        )
    except ManageClientError as exc:
        raise HTTPException(status_code=502, detail=exc.detail) from exc
    owned = [
        item for item in (sessions or [])
        if isinstance(item, dict) and (not agent or item.get("agentCode") == agent)
    ]
    owned.sort(key=lambda item: str(item.get("updatedAt") or ""), reverse=True)
    return {
        "sessions": owned[offset:offset + limit],
        "total": len(owned),
    }
