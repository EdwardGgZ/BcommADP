"""平台侧记忆配置 HTTP 路由（SDK 有 Python API 无 HTTP 路由）。

配置读写走 SDK 的 memory.config_store，保证运行态立即生效；
平台只做 HTTP 契约适配，不另存一份可能不同步的配置。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from bocomagent.memory.config_store import (
    get_policy,
    list_policies,
    replace_policies,
)

router = APIRouter(prefix="/api/memory/config", tags=["platform-memory"])


@router.get("/{agent_id}")
async def get_memory_config(agent_id: str) -> Any:
    policy = get_policy(agent_id)
    return policy if policy is not None else {"enabled": False}


@router.put("/{agent_id}")
async def put_memory_config(agent_id: str, payload: dict[str, Any]) -> Any:
    data = payload.get("data") if "data" in payload else payload
    policies = dict(list_policies())
    policies[agent_id] = data
    replace_policies(policies)
    return data


@router.delete("/{agent_id}", status_code=204)
async def delete_memory_config(agent_id: str) -> None:
    policies = dict(list_policies())
    policies.pop(agent_id, None)
    replace_policies(policies)


@router.get("")
async def list_memory_configs() -> dict[str, Any]:
    policies = list_policies()
    return {"items": policies, "total": len(policies)}


@router.put("")
async def put_all_memory_configs(payload: dict[str, Any]) -> dict[str, Any]:
    """全局配置：payload 为 {agent_id: policy} 映射。"""
    replace_policies(payload)
    return payload
