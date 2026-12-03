"""平台侧凭证管理（SDK 只有底层类无路由，借鉴原平台 _credential.py 改造）。

SDK 有 ELLMCredential 与未装配的 /model/credential 路由（依赖原平台包），
故凭证 CRUD 固定走平台实现（能力开关 credential=platform），字段约定与
SDK 凭证类一致。接口路径对齐前端：/api/credential/*、/api/ellm-models。
凭证值以 JSON 存储；生产可接入 KMS，当前保留原平台明文契约。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api", tags=["platform-credentials"])

DOMAIN = "credentials"
BINDING = "agent_credentials"

# 凭证类型 schema：前端据此动态渲染表单
CREDENTIAL_SCHEMAS: list[dict[str, Any]] = [
    {"type": "bocom_ellm_credential", "name": "ELLM 凭证",
     "fields": ["api_key", "base_url", "scene_code", "api_key_url"]},
    {"type": "openai", "name": "OpenAI",
     "fields": ["api_key", "base_url", "organization"]},
    {"type": "deepseek", "name": "DeepSeek", "fields": ["api_key", "base_url"]},
    {"type": "dashscope", "name": "通义千问", "fields": ["api_key", "base_url"]},
    {"type": "anthropic", "name": "Anthropic", "fields": ["api_key", "base_url"]},
    {"type": "gemini", "name": "Gemini", "fields": ["api_key", "base_url"]},
    {"type": "moonshot", "name": "Moonshot", "fields": ["api_key", "base_url"]},
    {"type": "ollama", "name": "Ollama", "fields": ["base_url"]},
    {"type": "xai", "name": "xAI", "fields": ["api_key", "base_url"]},
]


def _view(record: dict[str, Any], *, owner: bool = True) -> dict[str, Any]:
    data = dict(record.get("data") or {})
    if not owner:
        data = {"type": data.get("type", ""), "name": data.get("name", "")}
    return {
        "id": record.get("id"),
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "user_id": record.get("user_id", ""),
        "data": data,
        "editable": owner,
    }


@router.get("/credential/schemas")
async def list_credential_schemas() -> dict[str, Any]:
    return {"schemas": CREDENTIAL_SCHEMAS}


@router.get("/credential/")
async def list_credentials() -> dict[str, Any]:
    records = await get_product_repository().list(DOMAIN)
    return {
        "items": [_view(r) for r in records],
        "total": len(records),
    }


@router.post("/credential/", status_code=201)
async def create_credential(payload: dict[str, Any]) -> dict[str, Any]:
    data = payload.get("data") or payload
    if not isinstance(data, dict) or not data.get("type"):
        raise HTTPException(status_code=400, detail="missing credential type")
    record = {
        "id": new_id(),
        "user_id": str(data.get("user_id") or "admin"),
        "data": data,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(DOMAIN, record)
    return {"credential_id": record["id"]}


@router.patch("/credential/{credential_id}")
async def update_credential(credential_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    record = await get_product_repository().get(DOMAIN, credential_id)
    if record is None:
        raise HTTPException(status_code=404, detail="credential not found")
    data = payload.get("data") or payload
    updated = await get_product_repository().update(
        DOMAIN, credential_id, {"data": data}
    )
    return _view(updated or record)


@router.delete("/credential/{credential_id}", status_code=204)
async def delete_credential(credential_id: str) -> None:
    if not await get_product_repository().delete(DOMAIN, credential_id):
        raise HTTPException(status_code=404, detail="credential not found")


# ── 前端兼容端点 ──────────────────────────────────────────────

@router.get("/ellm-models")
async def list_ellm_models() -> dict[str, Any]:
    """返回可用 ELLM 模型（从凭证配置推导）。"""
    records = await get_product_repository().list(DOMAIN)
    models = []
    for record in records:
        data = record.get("data") or {}
        if data.get("type") == "bocom_ellm_credential":
            models.append({
                "id": data.get("model") or "ellm",
                "name": data.get("model") or "ELLM",
                "credential_id": record["id"],
                "base_url": data.get("base_url", ""),
            })
    return {"items": models, "total": len(models)}


@router.get("/agent-credential/{agent_id}")
async def get_agent_credential(agent_id: str) -> dict[str, Any]:
    """查询 agent 绑定的凭证；绑定关系独立存储，凭证本体可复用。"""
    bindings = await get_product_repository().list(
        BINDING, filters={"agent_id": agent_id}
    )
    items = []
    for binding in bindings:
        credential = await get_product_repository().get(
            DOMAIN, binding["credential_id"]
        )
        if credential is None:
            continue
        data = credential.get("data") or {}
        items.append({
            "credential_id": credential["id"],
            "agent_id": agent_id,
            "type": data.get("type", ""),
            "name": data.get("name", ""),
        })
    return {"items": items, "total": len(items)}


async def _bind(agent_id: str, credential_id: str, user_id: str) -> None:
    existing = await get_product_repository().list(
        BINDING, filters={"agent_id": agent_id, "credential_id": credential_id}
    )
    if existing:
        return
    await get_product_repository().insert(BINDING, {
        "id": new_id(),
        "user_id": user_id,
        "agent_id": agent_id,
        "credential_id": credential_id,
        "created_at": now_iso(),
    })


@router.post("/agent-credential")
async def bind_agent_credential(payload: dict[str, Any]) -> dict[str, Any]:
    agent_id = str(payload.get("agent_id") or "")
    credential_id = str(payload.get("credential_id") or "")
    if not agent_id or not credential_id:
        raise HTTPException(status_code=400, detail="missing agent_id or credential_id")
    if await get_product_repository().get(DOMAIN, credential_id) is None:
        raise HTTPException(status_code=404, detail="credential not found")
    await _bind(agent_id, credential_id, str(payload.get("user_id") or "admin"))
    return {"success": True, "credential_id": credential_id, "agent_id": agent_id}


@router.put("/agent-credential/{agent_id}")
async def replace_agent_credential(
    agent_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """全量替换 agent 的凭证绑定。"""
    credential_id = str(payload.get("credential_id") or "")
    if credential_id and await get_product_repository().get(DOMAIN, credential_id) is None:
        raise HTTPException(status_code=404, detail="credential not found")
    for binding in await get_product_repository().list(
        BINDING, filters={"agent_id": agent_id}
    ):
        if binding["credential_id"] != credential_id:
            await get_product_repository().delete(BINDING, binding["id"])
    if credential_id:
        await _bind(agent_id, credential_id, str(payload.get("user_id") or "admin"))
    return {"success": True, "agent_id": agent_id, "credential_id": credential_id}


@router.get("/model/credential")
async def get_model_credential(credential_id: str) -> dict[str, Any]:
    record = await get_product_repository().get(DOMAIN, credential_id)
    if record is None:
        return {}
    data = record.get("data") or {}
    return {
        "credential_id": record["id"],
        "type": data.get("type", ""),
        "name": data.get("name", ""),
        "scene_code": data.get("scene_code", ""),
        "api_key_url": data.get("api_key_url", ""),
        "base_url": data.get("base_url", ""),
    }


@router.patch("/model/credential/{credential_id}")
async def patch_model_credential(
    credential_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    return await update_credential(credential_id, payload)
