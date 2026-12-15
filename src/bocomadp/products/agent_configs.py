"""per-agent 配置快照的通用存取。

每个 (agent_code, config_type) 唯一对应一条记录，配置正文放 payload.data。
知识库绑定、记忆配置等都基于本模块，避免各自拼接 key 或重复 CRUD。
"""

from __future__ import annotations

from typing import Any

from .store import get_product_repository, new_id, now_iso

DOMAIN = "agent_configs"


async def get_config(
    agent_code: str, config_type: str, default: dict[str, Any]
) -> Any:
    items = await get_product_repository().list(
        DOMAIN, filters={"agent_code": agent_code, "config_type": config_type}
    )
    if not items:
        return default
    return items[0].get("data") or default


async def put_config(
    agent_code: str, config_type: str, payload: dict[str, Any]
) -> Any:
    data = payload.get("data") if "data" in payload else payload
    user_id = str(payload.get("user_id") or "admin")
    items = await get_product_repository().list(
        DOMAIN, filters={"agent_code": agent_code, "config_type": config_type}
    )
    if items:
        updated = await get_product_repository().update(
            DOMAIN, items[0]["id"], {"data": data}
        )
        return (updated or {}).get("data") or data
    await get_product_repository().insert(DOMAIN, {
        "id": new_id(),
        "user_id": user_id,
        "agent_code": agent_code,
        "config_type": config_type,
        "data": data,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    })
    return data
