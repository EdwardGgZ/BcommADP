"""平台侧记忆配置 HTTP 路由（SDK 有 Python API 无 HTTP 路由）。

配置读写经 ``MemoryPolicyPort`` 落到框架存储，保证运行态立即生效；
平台只做 HTTP 契约适配，不另存一份可能不同步的配置。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ..adapters.bocomagent import get_memory_policy

router = APIRouter(prefix="/api/memory/config", tags=["platform-memory"])


@router.get("/{agent_code}")
async def get_memory_config(agent_code: str) -> Any:
    policy = get_memory_policy().get(agent_code)
    return policy if policy is not None else {"enabled": False}


@router.put("/{agent_code}")
async def put_memory_config(agent_code: str, payload: dict[str, Any]) -> Any:
    data: dict[str, Any] = payload["data"] if "data" in payload else payload
    store = get_memory_policy()
    policies = store.list()
    policies[agent_code] = data
    await store.replace(policies)
    return data


@router.delete("/{agent_code}", status_code=204)
async def delete_memory_config(agent_code: str) -> None:
    store = get_memory_policy()
    policies = store.list()
    policies.pop(agent_code, None)
    await store.replace(policies)


@router.get("")
async def list_memory_configs() -> dict[str, Any]:
    policies = get_memory_policy().list()
    return {"items": policies, "total": len(policies)}


@router.put("")
async def put_all_memory_configs(payload: dict[str, Any]) -> dict[str, Any]:
    """全局配置：payload 为 {agent_code: policy} 映射。"""
    await get_memory_policy().replace(payload)
    return payload
