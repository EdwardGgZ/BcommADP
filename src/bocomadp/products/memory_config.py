"""平台侧记忆配置（SDK 有 MemoryMiddleware 但无 HTTP 配置路由）。

配置存于 agent_configs；要下发生效时由前端把同一份配置写入 agent profile。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from .agent_configs import get_config, put_config

router = APIRouter(prefix="/api/memory/config", tags=["platform-memory"])
CONFIG_TYPE = "memory"


@router.get("/{agent_id}")
async def get_memory_config(agent_id: str) -> Any:
    return await get_config(agent_id, CONFIG_TYPE, {"enabled": False})


@router.put("/{agent_id}")
async def put_memory_config(
    agent_id: str, payload: dict[str, Any]
) -> Any:
    return await put_config(agent_id, CONFIG_TYPE, payload)
