"""平台侧并发限额与用量统计（SDK 无此能力，借鉴原平台）。

并发限额是平台运营配置；用量记录由平台在会话生命周期中累计。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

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


# ── 并发限额 ────────────────────────────────────────────────────

@router.get("/agents/limits")
async def list_limits() -> dict[str, Any]:
    records = await get_product_repository().list(LIMITS)
    return {"items": [_view(r) for r in records], "total": len(records)}


@router.get("/agents/{agent_code}/concurrency")
async def get_concurrency(agent_code: str) -> dict[str, Any]:
    records = await get_product_repository().list(LIMITS, filters={"agent_code": agent_code})
    if not records:
        return {"agent_code": agent_code, "limit": 10, "chat_limit": 5}
    return _view(records[0])


@router.put("/agents/{agent_code}/concurrency")
async def set_concurrency(agent_code: str, payload: dict[str, Any]) -> dict[str, Any]:
    repo = get_product_repository()
    records = await repo.list(LIMITS, filters={"agent_code": agent_code})
    data = dict(payload)
    data["agent_code"] = agent_code
    if records:
        updated = await repo.update(LIMITS, records[0]["id"], {"payload": data})
        return _view(updated or records[0])
    record = {
        "id": new_id(),
        "user_id": str(payload.get("user_id") or "admin"),
        "agent_code": agent_code,
        "payload": data,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await repo.insert(LIMITS, record)
    return _view(record)


@router.delete("/agents/{agent_code}/concurrency", status_code=204)
async def delete_concurrency(agent_code: str) -> None:
    repo = get_product_repository()
    for record in await repo.list(LIMITS, filters={"agent_code": agent_code}):
        await repo.delete(LIMITS, record["id"])


@router.get("/agents/chat-concurrency")
async def list_chat_concurrency() -> dict[str, Any]:
    records = await get_product_repository().list(LIMITS)
    return {"items": [_view(r) for r in records], "total": len(records)}


@router.put("/agents/chat-concurrency")
async def set_chat_concurrency(payload: dict[str, Any]) -> dict[str, Any]:
    return await set_concurrency(str(payload.get("agent_code") or ""), payload)


@router.delete("/agents/chat-concurrency/{agent_code}", status_code=204)
async def delete_chat_concurrency(agent_code: str) -> None:
    await delete_concurrency(agent_code)


# ── 用量统计 ────────────────────────────────────────────────────

@router.post("/sessions/usage", status_code=201)
async def record_usage(payload: dict[str, Any]) -> dict[str, Any]:
    record = {
        "id": new_id(),
        "user_id": str(payload.get("user_id") or "admin"),
        "agent_code": str(payload.get("agent_code") or ""),
        "payload": payload,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(USAGE, record)
    return _view(record)


@router.put("/sessions/usage")
async def update_usage(payload: dict[str, Any]) -> dict[str, Any]:
    usage_id = str(payload.get("id") or "")
    updated = await get_product_repository().update(USAGE, usage_id, {"payload": payload})
    if updated is None:
        raise HTTPException(status_code=404, detail="usage record not found")
    return _view(updated)


@router.get("/sessions/{session_id}/usage")
async def get_session_usage(session_id: str) -> dict[str, Any]:
    records = await get_product_repository().list(USAGE)
    matched = [r for r in records if (r.get("payload") or {}).get("session_id") == session_id]
    if not matched:
        return {"session_id": session_id, "total_tokens": 0, "calls": 0}
    totals = {"session_id": session_id, "total_tokens": 0, "calls": len(matched)}
    for record in matched:
        totals["total_tokens"] += int((record.get("payload") or {}).get("tokens", 0))
    return totals


@router.get("/sessions/usage/agents")
async def usage_by_agents() -> dict[str, Any]:
    records = await get_product_repository().list(USAGE)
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
    agent_code: str | None = None, limit: int = 20, offset: int = 0
) -> dict[str, Any]:
    records = await get_product_repository().list(
        USAGE, filters={"agent_code": agent_code} if agent_code else None
    )
    return {
        "items": [_view(r) for r in records[offset:offset + limit]],
        "total": len(records),
    }


@router.get("/sessions/limit")
async def sessions_limit() -> dict[str, Any]:
    return {"limit": 100, "used": 0, "remaining": 100}
