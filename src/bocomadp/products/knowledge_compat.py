"""平台侧 Agent 知识库绑定路由（cross-search-config / cross-search-refs）。

SDK 无知识库能力，前端原始契约由平台承接；配置正文统一存于 agent_configs。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from .agent_configs import get_config, put_config

router = APIRouter(prefix="/api/agents", tags=["platform-agent-knowledge"])

CONFIG = "cross_search_config"
REFS = "cross_search_refs"


@router.get("/{agent_id}/cross-search-config")
async def get_cross_search_config(agent_id: str) -> Any:
    return await get_config(
        agent_id, CONFIG, {"knowledge_bases": [], "enabled": False}
    )


@router.put("/{agent_id}/cross-search-config")
async def put_cross_search_config(
    agent_id: str, payload: dict[str, Any]
) -> Any:
    return await put_config(agent_id, CONFIG, payload)


@router.get("/{agent_id}/cross-search-refs")
async def get_cross_search_refs(agent_id: str) -> Any:
    return await get_config(agent_id, REFS, {"references": []})


@router.put("/{agent_id}/cross-search-refs")
async def put_cross_search_refs(
    agent_id: str, payload: dict[str, Any]
) -> Any:
    return await put_config(agent_id, REFS, payload)
