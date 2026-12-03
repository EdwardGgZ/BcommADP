"""平台侧记忆配置（SDK 有 MemoryMiddleware 但无 HTTP 配置路由）。

配置存于平台 per-agent 设置表；SDK 运行时仍按 ``profile.config.memory``
消费，需要下发生效时由前端把同一份配置写入 agent profile。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api/memory/config", tags=["platform-memory"])
DOMAIN = "agent_kb_bindings"
SUFFIX = "memory"


def _key(agent_id: str) -> str:
    return f"{agent_id}#{SUFFIX}"


async def _find(agent_id: str) -> dict[str, Any] | None:
    items = await get_product_repository().list(
        DOMAIN, filters={"agent_id": _key(agent_id)}
    )
    return items[0] if items else None


@router.get("/{agent_id}")
async def get_memory_config(agent_id: str) -> Any:
    record = await _find(agent_id)
    return (record or {}).get("data") or {"enabled": False}


@router.put("/{agent_id}")
async def put_memory_config(
    agent_id: str, payload: dict[str, Any]
) -> Any:
    data = payload.get("data") if "data" in payload else payload
    record = await _find(agent_id)
    if record:
        updated = await get_product_repository().update(
            DOMAIN, record["id"], {"data": data}
        )
        return (updated or {}).get("data") or data
    new_record = {
        "id": new_id(),
        "user_id": str(payload.get("user_id") or "admin"),
        "agent_id": _key(agent_id),
        "data": data,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(DOMAIN, new_record)
    return data
