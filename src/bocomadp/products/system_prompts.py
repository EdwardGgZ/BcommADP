"""平台公共系统提示词：持久化真源与管理 API。

提示词按 ``agent_code`` 覆盖全局默认（``global``），由
``runtime/middlewares/prompt_context.py`` 在 SDK ``on_system_prompt``
钩子中读取并注入，不写入任何 Agent 的 SDK 配置。
"""

from __future__ import annotations

from typing import Any

from fastapi import Request
from pydantic import BaseModel, Field

from .identity import platform_router, require_reviewer
from .store import get_product_repository

DOMAIN = "system_prompts"
GLOBAL_KEY = "global"

router = platform_router(prefix="/api/system-prompt", tags=["platform-system-prompt"])


class PromptUpdate(BaseModel):
    content: str = Field(description="提示词内容")


class PromptCreate(BaseModel):
    content: str = Field(description="提示词内容")
    agent_code: str | None = Field(default=None, description="智能体编码；留空为全局")


def _view(key: str, content: str, is_default: bool) -> dict[str, Any]:
    return {"key": key, "content": content, "is_default": is_default}


async def get_prompt(agent_code: str = "") -> str:
    """读取生效提示词：智能体级优先，缺失回退全局。"""
    repo = get_product_repository()
    key = str(agent_code or "").strip()
    record = await repo.get(DOMAIN, key) if key and key != GLOBAL_KEY else None
    if record is None:
        record = await repo.get(DOMAIN, GLOBAL_KEY)
    return str((record or {}).get("content") or "")


async def save_prompt(key: str, content: str) -> dict[str, Any]:
    """创建或覆盖指定键的提示词。"""
    repo = get_product_repository()
    row = {"id": key, "agent_code": key, "content": content}
    existing = await repo.get(DOMAIN, key)
    if existing is None:
        return await repo.insert(DOMAIN, row)
    return await repo.update(DOMAIN, key, {"content": content}) or row


async def delete_prompt(key: str) -> bool:
    return await get_product_repository().delete(DOMAIN, key)


@router.get("")
async def list_prompts(request: Request) -> dict[str, Any]:
    rows = await get_product_repository().list(DOMAIN)
    items = [
        _view(row["id"], str(row.get("content") or ""), row["id"] == GLOBAL_KEY)
        for row in rows
    ]
    return {"items": items, "total": len(items)}


@router.post("", status_code=201)
async def create_prompt(body: PromptCreate, request: Request) -> dict[str, Any]:
    await require_reviewer(request)
    key = (body.agent_code or "").strip() or GLOBAL_KEY
    await save_prompt(key, body.content)
    return _view(key, body.content, key == GLOBAL_KEY)


@router.get("/global")
async def get_global_prompt(request: Request) -> dict[str, Any]:
    row = await get_product_repository().get(DOMAIN, GLOBAL_KEY)
    return _view(GLOBAL_KEY, str((row or {}).get("content") or ""), True)


@router.put("/global")
async def update_global_prompt(
    body: PromptUpdate, request: Request
) -> dict[str, Any]:
    await require_reviewer(request)
    await save_prompt(GLOBAL_KEY, body.content)
    return _view(GLOBAL_KEY, body.content, True)


@router.delete("/global")
async def delete_global_prompt(request: Request) -> dict[str, Any]:
    await require_reviewer(request)
    return {"deleted": await delete_prompt(GLOBAL_KEY), "key": GLOBAL_KEY}


@router.get("/{agent_code}")
async def get_agent_prompt(agent_code: str, request: Request) -> dict[str, Any]:
    row = await get_product_repository().get(DOMAIN, agent_code)
    content = str((row or {}).get("content") or "")
    return _view(agent_code, content or await get_prompt(), row is None)


@router.put("/{agent_code}")
async def update_agent_prompt(
    agent_code: str, body: PromptUpdate, request: Request
) -> dict[str, Any]:
    await require_reviewer(request)
    await save_prompt(agent_code, body.content)
    return _view(agent_code, body.content, False)


@router.delete("/{agent_code}")
async def delete_agent_prompt(agent_code: str, request: Request) -> dict[str, Any]:
    await require_reviewer(request)
    return {"deleted": await delete_prompt(agent_code), "key": agent_code}


__all__ = ["GLOBAL_KEY", "delete_prompt", "get_prompt", "router", "save_prompt"]
