"""平台侧并发限额与用量统计（SDK 无此能力，借鉴原平台）。

并发限额是平台运营配置（仅审批人/管理员可管理）；用量记录由平台在会话
生命周期中累计，读取按 owner 隔离：审批人看全量，普通用户只看本人数据。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from .identity import current_user, require_reviewer
from .ownership import (
    OwnershipError,
    require_record_access,
    request_scope,
    visible_owner,
)
from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api", tags=["platform-usage"])
LIMITS = "concurrency_limits"
USAGE = "usage_records"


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


# ── 并发限额（审批人/管理员管理）──────────────────────────────

@router.get("/agents/limits")
async def list_limits(request: Request) -> dict[str, Any]:
    await require_reviewer(request)
    records = await get_product_repository().list(LIMITS)
    return {"items": [_view(r) for r in records], "total": len(records)}


@router.get("/agents/{agent_code}/concurrency")
async def get_concurrency(agent_code: str, request: Request) -> dict[str, Any]:
    await require_reviewer(request)
    records = await get_product_repository().list(
        LIMITS, filters={"agent_code": agent_code}
    )
    if not records:
        return {"agent_code": agent_code, "limit": 10, "chat_limit": 5}
    return _view(records[0])


async def _save_concurrency(
    agent_code: str, payload: dict[str, Any], *, operator: str
) -> dict[str, Any]:
    repo = get_product_repository()
    records = await repo.list(LIMITS, filters={"agent_code": agent_code})
    data = dict(payload)
    data["agent_code"] = agent_code
    if records:
        updated = await repo.update(LIMITS, records[0]["id"], {"payload": data})
        return _view(updated or records[0])
    record = {
        "id": new_id(),
        "user_id": operator,
        "agent_code": agent_code,
        "payload": data,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await repo.insert(LIMITS, record)
    return _view(record)


@router.put("/agents/{agent_code}/concurrency")
async def set_concurrency(
    agent_code: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    operator = await require_reviewer(request)
    return await _save_concurrency(agent_code, payload, operator=operator)


@router.delete("/agents/{agent_code}/concurrency", status_code=204)
async def delete_concurrency(agent_code: str, request: Request) -> None:
    await require_reviewer(request)
    repo = get_product_repository()
    for record in await repo.list(LIMITS, filters={"agent_code": agent_code}):
        await repo.delete(LIMITS, record["id"])


@router.get("/agents/chat-concurrency")
async def list_chat_concurrency(request: Request) -> dict[str, Any]:
    return await list_limits(request)


@router.put("/agents/chat-concurrency")
async def set_chat_concurrency(
    payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    operator = await require_reviewer(request)
    return await _save_concurrency(
        str(payload.get("agent_code") or ""), payload, operator=operator
    )


@router.delete("/agents/chat-concurrency/{agent_code}", status_code=204)
async def delete_chat_concurrency(agent_code: str, request: Request) -> None:
    await delete_concurrency(agent_code, request)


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
