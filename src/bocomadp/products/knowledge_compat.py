"""平台侧 Agent 知识库绑定兼容路由（cross-search-config / cross-search-refs）。

SDK 无知识库能力，前端原始契约 ``/api/agents/{id}/cross-search-*`` 由平台承接。
两类配置共用 per-agent 设置表，用 ``{agent_id}#config`` / ``#refs`` 区分。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api/agents", tags=["platform-agent-knowledge"])
DOMAIN = "agent_kb_bindings"


def _key(agent_id: str, kind: str) -> str:
    return f"{agent_id}#{kind}"


async def _find(agent_id: str, kind: str) -> dict[str, Any] | None:
    items = await get_product_repository().list(
        DOMAIN, filters={"agent_id": _key(agent_id, kind)}
    )
    return items[0] if items else None


def _extract(payload: dict[str, Any]) -> Any:
    return payload.get("data") if "data" in payload else payload


async def _read(agent_id: str, kind: str, empty: dict[str, Any]) -> Any:
    record = await _find(agent_id, kind)
    return (record or {}).get("data") or empty


async def _write(agent_id: str, kind: str, payload: dict[str, Any]) -> Any:
    data = _extract(payload)
    record = await _find(agent_id, kind)
    if record:
        updated = await get_product_repository().update(
            DOMAIN, record["id"], {"data": data}
        )
        return (updated or {}).get("data") or data
    new_record = {
        "id": new_id(),
        "user_id": str(payload.get("user_id") or "admin"),
        "agent_id": _key(agent_id, kind),
        "data": data,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(DOMAIN, new_record)
    return data


@router.get("/{agent_id}/cross-search-config")
async def get_cross_search_config(agent_id: str) -> Any:
    return await _read(agent_id, "config", {"knowledge_bases": [], "enabled": False})


@router.put("/{agent_id}/cross-search-config")
async def put_cross_search_config(
    agent_id: str, payload: dict[str, Any]
) -> Any:
    return await _write(agent_id, "config", payload)


@router.get("/{agent_id}/cross-search-refs")
async def get_cross_search_refs(agent_id: str) -> Any:
    return await _read(agent_id, "refs", {"references": []})


@router.put("/{agent_id}/cross-search-refs")
async def put_cross_search_refs(
    agent_id: str, payload: dict[str, Any]
) -> Any:
    return await _write(agent_id, "refs", payload)
