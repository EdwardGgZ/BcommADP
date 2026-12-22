"""平台侧凭证管理（SDK 只有底层类无路由，借鉴原平台 _credential.py 改造）。

SDK 有 ELLMCredential 与未装配的 /model/credential 路由（依赖原平台包），
故凭证 CRUD 固定走平台实现（能力开关 credential=platform），字段约定与
SDK 凭证类一致。接口路径对齐前端：/api/credential/*、/api/ellm-models。
凭证值以 JSON 存储；生产可接入 KMS，当前保留原平台明文契约。
"""

from __future__ import annotations

import os
from typing import Any

from fastapi import HTTPException, Request

from ..config import PlatformSettings, SdkAdapterSettings
from ..scenarios import UNSCOPED_SCENE
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError
from ..storage import new_repository
from ..versions import AgentVersionService, AgentVersionServiceError
from .identity import current_user, platform_router
from .ownership import (
    OwnershipError,
    owner_filters,
    require_agent_owner,
    require_record,
    request_scope,
)
from .store import get_product_repository, new_id, now_iso

router = platform_router(prefix="/api", tags=["platform-credentials"])

DOMAIN = "credentials"
BINDING = "agent_credentials"
ELLM_CREDENTIAL_TYPE = "bocom_ellm_credential"


def _version_service() -> AgentVersionService:
    settings = PlatformSettings.from_env()
    return AgentVersionService(
        ManageClient(SdkAdapterSettings.from_env()),
        new_repository(settings.storage_backend),
    )


def _env(name: str) -> str:
    return os.environ.get(name, "")


async def resolve_agent_scene_code(agent_code: str, *, repository: Any = None) -> str:
    """解析 agent 的 ELLM 场景码；未绑定凭证时归入公开作用域。

    公开 agent 没有 ELLM 凭证，其版本可被任意场景绑定。
    ``repository`` 可注入调用方已持有的仓储（如审批链路），避免重复开库。
    """
    repository = repository or get_product_repository()
    for binding in await repository.list(BINDING, filters={"agent_code": agent_code}):
        credential = await repository.get(DOMAIN, binding["credential_id"])
        if credential is None:
            continue
        data = credential.get("data") or {}
        if data.get("type") != ELLM_CREDENTIAL_TYPE:
            continue
        scene_code = str(data.get("scene_code") or "").strip()
        if scene_code:
            return scene_code
    return UNSCOPED_SCENE


async def _insert_credential(data: dict[str, Any], *, user_id: str) -> dict[str, Any]:
    record = {
        "id": new_id(),
        "user_id": user_id,
        "data": dict(data),
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(DOMAIN, record)
    return record


async def ensure_scene_credential(scene_code: str, *, user_id: str = "admin") -> str:
    """按（用户 + 场景码）复用已有 ELLM 凭证，没有则创建，返回凭证 id。

    同一用户同一场景码的多个 agent 共用一份凭证，避免凭证随智能体数量
    膨胀；不同用户的凭证彼此隔离，不跨 owner 复用。
    """
    repository = get_product_repository()
    for record in await repository.list(DOMAIN, filters={"user_id": user_id}):
        data = record.get("data") or {}
        if (
            data.get("type") == ELLM_CREDENTIAL_TYPE
            and str(data.get("scene_code") or "").strip() == scene_code
        ):
            return str(record["id"])
    created = await _insert_credential(
        {
            "type": ELLM_CREDENTIAL_TYPE,
            "scene_code": scene_code,
            "api_key": "EMPTY",
            "api_key_url": _env("ELLM_API_KEY_URL"),
            "base_url": _env("ELLM_BASE_URL"),
            "user_id": user_id,
        },
        user_id=user_id,
    )
    return str(created["id"])


async def bind_scene(agent_code: str, scene_code: str, *, user_id: str = "admin") -> None:
    """把 agent 绑定到场景码对应的 ELLM 凭证（复用或新建）。"""
    credential_id = await ensure_scene_credential(scene_code, user_id=user_id)
    await _bind(agent_code, credential_id, user_id)


async def unbind_scene(agent_code: str) -> None:
    """清空 agent 的 ELLM 场景绑定（场景码改为无归属时）。"""
    repository = get_product_repository()
    for binding in await repository.list(BINDING, filters={"agent_code": agent_code}):
        await repository.delete(BINDING, binding["id"])


async def record_first_version(agent_code: str) -> None:
    """为尚无版本的 agent 补记首版本（存量兜底；新建路径在创建时已记）。"""
    scene_code = await resolve_agent_scene_code(agent_code)
    try:
        await _version_service().record_sdk_state(
            agent_code, scene_code=scene_code, only_if_empty=True
        )
    except (AgentVersionServiceError, ManageClientError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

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


def _ownership_http_error(exc: OwnershipError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


async def _require_credential(
    credential_id: str, request: Request
) -> tuple[str, dict[str, Any]]:
    operator = current_user(request)
    try:
        record = await require_record(
            get_product_repository(),
            DOMAIN,
            credential_id,
            operator,
            resource="凭证",
            code=credential_id,
        )
    except OwnershipError as exc:
        raise _ownership_http_error(exc) from exc
    return operator, record


async def _require_agent_access(
    agent_code: str, request: Request
) -> tuple[str, dict[str, Any]]:
    operator = current_user(request)
    service = AgentService(ManageClient(SdkAdapterSettings.from_env()))
    try:
        agent = await require_agent_owner(service, agent_code, operator)
    except OwnershipError as exc:
        raise _ownership_http_error(exc) from exc
    except ManageClientError as exc:
        status = 404 if exc.status_code == 404 else 502
        raise HTTPException(status_code=status, detail=exc.detail) from exc
    except AgentServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return operator, agent


@router.get("/credential/schemas")
async def list_credential_schemas() -> dict[str, Any]:
    return {"schemas": CREDENTIAL_SCHEMAS}


@router.get("/credential/")
async def list_credentials(request: Request) -> dict[str, Any]:
    operator, all_access = await request_scope(request)
    records = await get_product_repository().list(
        DOMAIN, filters=owner_filters(None if all_access else operator)
    )
    return {
        "items": [_view(r) for r in records],
        "total": len(records),
    }


@router.post("/credential/", status_code=201)
async def create_credential(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    data = payload.get("data") or payload
    if not isinstance(data, dict) or not data.get("type"):
        raise HTTPException(status_code=400, detail="missing credential type")
    operator = current_user(request)
    record = await _insert_credential(data, user_id=operator)
    return {"credential_id": record["id"]}


@router.patch("/credential/{credential_id}")
async def update_credential(
    credential_id: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    _, record = await _require_credential(credential_id, request)
    data = payload.get("data") or payload
    updated = await get_product_repository().update(
        DOMAIN, credential_id, {"data": data}
    )
    return _view(updated or record)


@router.delete("/credential/{credential_id}", status_code=204)
async def delete_credential(credential_id: str, request: Request) -> None:
    await _require_credential(credential_id, request)
    if not await get_product_repository().delete(DOMAIN, credential_id):
        raise HTTPException(status_code=404, detail="credential not found")


# ── 模型凭证与绑定端点 ────────────────────────────────────────

@router.get("/ellm-models")
async def list_ellm_models(request: Request) -> dict[str, Any]:
    """返回当前用户可见的 ELLM 模型（从凭证配置推导）。"""
    operator, all_access = await request_scope(request)
    records = await get_product_repository().list(
        DOMAIN, filters=owner_filters(None if all_access else operator)
    )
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


@router.get("/agent-credential/{agent_code}")
async def get_agent_credential(agent_code: str, request: Request) -> dict[str, Any]:
    """查询 agent 绑定的凭证；绑定关系独立存储，凭证本体可复用。"""
    await _require_agent_access(agent_code, request)
    bindings = await get_product_repository().list(
        BINDING, filters={"agent_code": agent_code}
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
            "agent_code": agent_code,
            "type": data.get("type", ""),
            "name": data.get("name", ""),
        })
    return {"items": items, "total": len(items)}


async def _bind(agent_code: str, credential_id: str, user_id: str) -> None:
    existing = await get_product_repository().list(
        BINDING, filters={"agent_code": agent_code, "credential_id": credential_id}
    )
    if existing:
        return
    await get_product_repository().insert(BINDING, {
        "id": new_id(),
        "user_id": user_id,
        "agent_code": agent_code,
        "credential_id": credential_id,
        "created_at": now_iso(),
    })


@router.post("/agent-credential")
async def bind_agent_credential(
    payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    agent_code = str(payload.get("agent_code") or "")
    credential_id = str(payload.get("credential_id") or "")
    if not agent_code or not credential_id:
        raise HTTPException(status_code=400, detail="missing agent_code or credential_id")
    operator, _ = await _require_agent_access(agent_code, request)
    await _require_credential(credential_id, request)
    await _bind(agent_code, credential_id, operator)
    await record_first_version(agent_code)
    return {"success": True, "credential_id": credential_id, "agent_code": agent_code}


@router.put("/agent-credential/{agent_code}")
async def replace_agent_credential(
    agent_code: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    """全量替换 agent 的凭证绑定。"""
    credential_id = str(payload.get("credential_id") or "")
    operator, _ = await _require_agent_access(agent_code, request)
    if credential_id:
        await _require_credential(credential_id, request)
    for binding in await get_product_repository().list(
        BINDING, filters={"agent_code": agent_code}
    ):
        if binding["credential_id"] != credential_id:
            await get_product_repository().delete(BINDING, binding["id"])
    if credential_id:
        await _bind(agent_code, credential_id, operator)
        await record_first_version(agent_code)
    return {"success": True, "agent_code": agent_code, "credential_id": credential_id}


@router.get("/model/credential")
async def get_model_credential(
    credential_id: str, request: Request
) -> dict[str, Any]:
    _, record = await _require_credential(credential_id, request)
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
    credential_id: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    result = await update_credential(credential_id, payload, request)
    for binding in await get_product_repository().list(
        BINDING, filters={"credential_id": credential_id}
    ):
        await record_first_version(binding["agent_code"])
    return result
