"""平台侧 MCP / Skill / Hub 能力门面。

默认代理 SDK 原生能力（``/api/config/skills``、``/api/config/mcp-tools``、
``/api/manage/*``、``/api/skill/jiaoxin/*``）。仅当能力开关切到
``platform`` 或 SDK 缺失该能力（MCP Hub 目录）时，才走平台自建存储。

切换方式：``BOCOMADP_CAPABILITY_SKILL/MCP/SKILL_HUB=platform`` 或
``PATCH /platform/capabilities/{name}``。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

from ..capabilities import get_backend
from ..config import SdkAdapterSettings
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.skill_service import (
    SkillConflictError,
    SkillForbiddenError,
    SkillNotFoundError,
    SkillService,
    SkillServiceError,
)
from .identity import current_login_name, current_user, platform_router, require_reviewer
from .ownership import (
    OwnershipError,
    owner_filters,
    require_record,
    visible_owner,
)
from .store import get_product_repository, new_id, now_iso

router = platform_router(prefix="/api", tags=["platform-tools"])
logger = logging.getLogger("bocomadp.products.tools")

MCP = "mcps"
SKILL = "skills"


def _client() -> ManageClient:
    return ManageClient(SdkAdapterSettings.from_env())


def _as_http_error(exc: ManageClientError) -> HTTPException:
    return HTTPException(status_code=502, detail=exc.detail)


def _skill_service() -> SkillService:
    return SkillService(_client())


def _frontend_skill_view(item: dict[str, Any]) -> dict[str, Any]:
    """平台内部技能视图转前端技能页面契约。"""
    code = item.get("skill_code") or ""
    from .tool_names import SKILL_DISPLAY_NAMES

    return {
        "id": code,
        "skill_code": code,
        "name": code,
        "displayName": SKILL_DISPLAY_NAMES.get(code) or item.get("skill_name") or code,
        "description": item.get("description", ""),
        "status": item.get("status", "ONLINE"),
        "enabled": bool(item.get("enabled", True)),
        "mcpTools": item.get("mcp_tools") or [],
        "version": item.get("version"),
        "skillDir": item.get("skill_dir"),
        "source": item.get("source") or "sdk",
        "private": bool(item.get("private", False)),
    }


def _frontend_hub_card_view(item: dict[str, Any]) -> dict[str, Any]:
    """平台内部技能市场卡片转技能页面契约。"""
    return {
        "cardId": item.get("card_id"),
        "skillCode": item.get("skill_code"),
        "slug": item.get("slug"),
        "name": item.get("name"),
        "displayName": item.get("display_name"),
        "summary": item.get("summary"),
        "description": item.get("description"),
        "labels": item.get("labels") or [],
        "downloadCount": item.get("download_count", 0),
        "starCount": item.get("star_count", 0),
        "ratingAvg": item.get("rating_avg", 0),
        "publisherName": item.get("publisher_name") or "",
        "namespace": item.get("namespace") or "",
        "version": item.get("version") or "",
        "headlineVersion": item.get("headline_version") or {},
        "publishedVersion": item.get("published_version") or {},
    }


def _sdk_mcp_view(item: dict[str, Any]) -> dict[str, Any]:
    """把 SDK manage ``tools`` 资源（驼峰契约）转换为平台 MCP 工具视图。"""
    code = item.get("toolCode") or ""
    config = item.get("toolConfig") or {}
    return {
        "id": code,
        "name": code,
        "displayName": item.get("toolName") or code,
        "description": item.get("description", ""),
        "enabled": item.get("status") == 1,
        "isStateful": bool(config.get("isStateful", False)),
        "serverUrl": config.get("baseUrl", ""),
        "toolType": item.get("toolType"),
        "version": item.get("version"),
        "source": "sdk",
    }


def _platform_mcp_view(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item.get("id"),
        "name": item.get("name", ""),
        "displayName": item.get("display_name", ""),
        "description": item.get("description", ""),
        "enabled": item.get("enabled", True),
        "isStateful": item.get("is_stateful", False),
        "tags": item.get("tags", []),
        "author": item.get("author"),
        "hubId": item.get("hub_id"),
        "version": item.get("version"),
        "source": "platform",
    }


# ── MCP 服务配置契约（标准 mcpServers ↔ SDK tool_config） ─────────

# 前端表单渲染与校验、后端归一化共用这一份字段契约，避免两端规则漂移。
_MCP_CODE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$"
_MCP_CODE_RE = re.compile(_MCP_CODE_PATTERN)
_MCP_HTTP_TYPES = ("streamableHttp", "streamable_http", "sse")
_MCP_HTTP_PREFIXES = ("http://", "https://")
_MCP_DEFAULT_HTTP_TYPE = "streamableHttp"

MCP_SCHEMA: dict[str, Any] = {
    "code": {
        "pattern": _MCP_CODE_PATTERN,
        "maxLength": 128,
        "description": "仅允许字母、数字、_.-，且以字母数字开头",
    },
    "transports": {
        "http": {
            "defaultType": _MCP_DEFAULT_HTTP_TYPE,
            "types": list(_MCP_HTTP_TYPES),
            "fields": {
                "baseUrl": {
                    "type": "string",
                    "required": True,
                    "prefixes": list(_MCP_HTTP_PREFIXES),
                },
                "headers": {"type": "stringMap"},
                "timeout": {"type": "positiveNumber"},
            },
        },
        "stdio": {
            "fields": {
                "command": {"type": "string", "required": True},
                "args": {"type": "stringList"},
                "env": {"type": "stringMap"},
            }
        },
    },
    "commonFields": {
        "name": {"type": "string"},
        "description": {"type": "string"},
        "isActive": {"type": "boolean", "default": True},
    },
}


class McpServersPayload(BaseModel):
    """MCP 配置契约：标准 ``mcpServers`` 单服务 bundle。"""

    model_config = {"extra": "forbid"}
    mcpServers: dict[str, dict[str, Any]] = Field(..., min_length=1, max_length=1)


def _mcp_server_row(code: str, server: dict[str, Any]) -> dict[str, Any]:
    """校验并把标准 MCP server 配置归一为 SDK ``tool_config`` 行。"""
    if not _MCP_CODE_RE.match(code):
        raise HTTPException(
            status_code=400,
            detail=f"MCP 服务名非法（仅允许字母、数字、_.-，且以字母数字开头）：{code}",
        )

    is_stdio = "command" in server
    config = dict(server)

    if is_stdio:
        command = server.get("command")
        if not isinstance(command, str) or not command.strip():
            raise HTTPException(status_code=400, detail=f"{code}: 缺少 command")
        args = server.get("args", [])
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise HTTPException(status_code=400, detail=f"{code}: args 必须是字符串数组")
        env = server.get("env", {})
        if not isinstance(env, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in env.items()
        ):
            raise HTTPException(status_code=400, detail=f"{code}: env 必须是字符串字典")
    else:
        base_url = server.get("baseUrl")
        if not isinstance(base_url, str) or not base_url.startswith(_MCP_HTTP_PREFIXES):
            raise HTTPException(status_code=400, detail=f"{code}: 缺少合法的 baseUrl")
        transport = str(server.get("type") or _MCP_DEFAULT_HTTP_TYPE)
        if transport not in _MCP_HTTP_TYPES:
            raise HTTPException(status_code=400, detail=f"{code}: 不支持的 type：{transport}")
        config["type"] = transport
        headers = server.get("headers", {})
        if not isinstance(headers, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in headers.items()
        ):
            raise HTTPException(status_code=400, detail=f"{code}: headers 必须是字符串字典")

    timeout = server.get("timeout")
    if timeout is not None and (
        isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0
    ):
        raise HTTPException(status_code=400, detail=f"{code}: timeout 必须为正数")

    enabled = server.get("isActive") is not False and not bool(server.get("disabled"))
    return {
        "tool_code": code,
        "tool_name": str(server.get("name") or code),
        "tool_type": "mcp_stdio" if is_stdio else "mcp_http",
        "description": str(server.get("description") or ""),
        "status": 1 if enabled else 0,
        "tool_config": config,
    }


def _sdk_row_to_mcp_servers(code: str, item: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """把 SDK manage ``tools`` 行还原为标准 ``mcpServers`` 单服务 bundle。"""
    config = {
        k: v
        for k, v in (item.get("toolConfig") or {}).items()
        if k not in ("name", "description", "isActive", "disabled")
    }
    config["name"] = str(item.get("toolName") or code)
    config["description"] = str(item.get("description") or "")
    config["isActive"] = item.get("status") == 1
    return {code: config}


# ── Skill 管理 ──────────────────────────────────────────────────

@router.get("/skill")
async def list_skills(request: Request) -> dict[str, Any]:
    if get_backend("skill") == "sdk":
        try:
            result = await _skill_service().list_available_skills(
                current_user(request)
            )
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        except SkillServiceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "items": [_frontend_skill_view(i) for i in result["items"]],
            "total": result["total"],
        }
    items = await get_product_repository().list(
        SKILL, filters={"user_id": current_user(request)}
    )
    return {"items": items, "total": len(items)}


@router.get("/skill/{skill_id}")
async def get_skill(skill_id: str, request: Request) -> dict[str, Any]:
    if get_backend("skill") == "sdk":
        try:
            item = await _skill_service().get_skill(skill_id)
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        return _frontend_skill_view(item)
    item = await get_product_repository().get(SKILL, skill_id)
    if item is None or item.get("user_id") != current_user(request):
        raise HTTPException(status_code=404, detail="skill not found")
    return item


@router.delete("/skill/{skill_id}", status_code=204)
async def delete_skill(skill_id: str, request: Request) -> None:
    if get_backend("skill") == "sdk":
        try:
            await _skill_service().delete_skill(skill_id)
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        return
    item = await get_product_repository().get(SKILL, skill_id)
    if item is None or item.get("user_id") != current_user(request):
        raise HTTPException(status_code=404, detail="skill not found")
    await get_product_repository().delete(SKILL, skill_id)


# ── MCP 管理 ────────────────────────────────────────────────────

def _ownership_http_error(exc: OwnershipError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


async def _require_mcp(mcp_id: str, request: Request) -> tuple[str, dict[str, Any]]:
    operator = current_user(request)
    try:
        record = await require_record(
            get_product_repository(),
            MCP,
            mcp_id,
            operator,
            resource="MCP",
            code=mcp_id,
        )
    except OwnershipError as exc:
        raise _ownership_http_error(exc) from exc
    return operator, record


@router.get("/mcp-schema")
async def get_mcp_schema() -> dict[str, Any]:
    """返回 MCP 表单契约；与新建/编辑校验共享同一份常量。"""
    return MCP_SCHEMA


@router.post("/mcps")
async def create_mcp(
    payload: McpServersPayload, request: Request
) -> dict[str, Any]:
    """按标准 ``mcpServers`` 配置新建 MCP 服务（写入 SDK tool_config 并热加载）。"""
    await require_reviewer(request)
    if get_backend("mcp") != "sdk":
        raise HTTPException(status_code=405, detail="仅 SDK 配置模式支持新建 MCP 服务")

    code, server = next(iter(payload.mcpServers.items()))
    row = _mcp_server_row(code, server)
    client = _client()
    try:
        await client.get_resource("tools", code)
    except ManageClientError as exc:
        if exc.status_code != 404:
            raise _as_http_error(exc) from exc
    else:
        raise HTTPException(status_code=409, detail=f"MCP 服务已存在：{code}")

    try:
        created = await client.create_resource("tools", row)
    except ManageClientError as exc:
        raise _as_http_error(exc) from exc
    item = created.get("item") if isinstance(created, dict) else created
    return {
        **_sdk_mcp_view(item),
        "mcpServers": _sdk_row_to_mcp_servers(code, item),
    }


@router.get("/mcps")
async def list_mcps(request: Request) -> dict[str, Any]:
    if get_backend("mcp") == "sdk":
        try:
            result = await _client().list_tools()
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        items = result.get("items") or []
        return {
            "items": [_sdk_mcp_view(i) for i in items],
            "total": result.get("total", len(items)),
        }
    owner = await visible_owner(current_user(request))
    items = await get_product_repository().list(
        MCP, filters=owner_filters(owner)
    )
    return {"items": [_platform_mcp_view(i) for i in items], "total": len(items)}


@router.get("/mcp/{mcp_id}")
async def get_mcp(mcp_id: str, request: Request) -> dict[str, Any]:
    if get_backend("mcp") == "sdk":
        try:
            item = await _client().get_resource("tools", mcp_id)
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        return {
            **_sdk_mcp_view(item),
            "mcpServers": _sdk_row_to_mcp_servers(mcp_id, item),
        }
    _, item = await _require_mcp(mcp_id, request)
    return _platform_mcp_view(item)


@router.patch("/mcp/{mcp_id}")
async def update_mcp(
    mcp_id: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    if get_backend("mcp") == "sdk":
        await require_reviewer(request)
        try:
            bundle = McpServersPayload.model_validate(payload)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors(include_url=False)) from exc
        code, server = next(iter(bundle.mcpServers.items()))
        if code != mcp_id:
            raise HTTPException(status_code=400, detail=f"不可修改 MCP 服务标识：{mcp_id}")
        row = _mcp_server_row(code, server)
        try:
            updated = await _client().update_resource("tools", mcp_id, payload=row)
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        item = updated.get("item") if isinstance(updated, dict) else updated
        return {
            **_sdk_mcp_view(item),
            "mcpServers": _sdk_row_to_mcp_servers(mcp_id, item),
        }
    _, item = await _require_mcp(mcp_id, request)
    changes = {k: payload[k] for k in ("name", "enabled", "values") if k in payload}
    if "display_name" in payload:
        changes["display_name"] = payload["display_name"]
    updated = await get_product_repository().update(MCP, mcp_id, changes)
    return _platform_mcp_view(updated or item)


@router.delete("/mcp/{mcp_id}", status_code=204)
async def delete_mcp(mcp_id: str, request: Request) -> None:
    if get_backend("mcp") == "sdk":
        await require_reviewer(request)
        try:
            await _client().delete_resource("tools", mcp_id)
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        return
    await _require_mcp(mcp_id, request)
    if not await get_product_repository().delete(MCP, mcp_id):
        raise HTTPException(status_code=404, detail="mcp not found")


# ── Hub 目录 ────────────────────────────────────────────────────

@router.get("/hub/skill")
async def list_skill_hubs() -> list[dict[str, Any]]:
    """平台对外固定使用 local hub；SDK 后端的交心市场只是其实现。"""
    if get_backend("skill_hub") == "sdk":
        return [{"hubId": "local", "displayName": "交心技能市场", "description": "SDK SkillHub"}]
    return [{"hubId": "local", "displayName": "本地技能 Hub", "description": "平台内置"}]


@router.get("/hub/mcp")
async def list_mcp_hubs() -> list[dict[str, Any]]:
    # SDK 无 MCP Hub 目录，始终走平台实现
    return [{"hubId": "local", "displayName": "本地 MCP Hub", "description": "平台内置"}]


@router.get("/hub/skill/{hub_id}/cards")
async def list_skill_cards(
    hub_id: str,
    request: Request,
    q: str = "",
    page: int = 1,
    size: int = 20,
    label: str = "",
    sort: str = "",
) -> dict[str, Any]:
    """分页返回技能卡片；筛选条件透传给 SDK 的上游查询参数。"""
    page = max(page, 1)
    if get_backend("skill_hub") == "sdk":
        result = await _skill_service().list_hub_cards(
            keyword=q,
            page=page,
            size=size,
            label=label,
            sort=sort,
            login_name=await current_login_name(request),
        )
        if result["degraded"]:
            return {
                "items": [],
                "total": 0,
                "degraded": True,
                "detail": result.get("detail", ""),
            }
        return {
            "items": [_frontend_hub_card_view(i) for i in result["items"]],
            "total": result["total"],
            "degraded": False,
        }
    cards = await get_product_repository().list(
        "hub_cards", filters={"hub_id": hub_id, "card_type": "skill"}
    )
    if q:
        cards = [c for c in cards if q.lower() in str(c.get("name", "")).lower()]
    if label:
        wanted = {item.strip().lower() for item in label.split(",") if item.strip()}
        cards = [
            card for card in cards
            if wanted & {
                str(item).lower()
                for item in (card.get("payload") or {}).get("labels") or []
            }
        ]
    start = (page - 1) * size
    return {
        "items": cards[start : start + size],
        "total": len(cards),
        "degraded": False,
    }


@router.get("/hub/skill/{hub_id}/cards/{card_id}")
async def get_skill_card(
    hub_id: str, card_id: str, request: Request
) -> dict[str, Any]:
    if get_backend("skill_hub") == "sdk":
        try:
            markdown = await _skill_service().get_hub_content(
                card_id, login_name=await current_login_name(request)
            )
            return {"skillCode": card_id, "markdown": markdown}
        except SkillServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except ManageClientError as exc:
            logger.warning("SkillHub 详情不可用: %s", str(exc.detail)[:200])
            raise HTTPException(status_code=502, detail=exc.detail) from exc
    card = await get_product_repository().get("hub_cards", card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="hub card not found")
    return card


@router.post("/hub/skill/{hub_id}/cards/{card_id}/install", status_code=201)
async def install_skill_card(
    hub_id: str,
    card_id: str,
    request: Request,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    operator = current_user(request)
    if get_backend("skill_hub") == "sdk":
        try:
            body = payload or {}
            installed = await _skill_service().install_from_hub(
                operator,
                card_id,
                skill_code=str(body.get("skill_code") or card_id),
                name=str(body.get("skill_name") or card_id),
                description=str(body.get("description") or ""),
                login_name=await current_login_name(request),
            )
            return {
                "success": True,
                "skill": _frontend_skill_view(installed),
            }
        except SkillConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except SkillForbiddenError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except SkillNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ManageClientError as exc:
            logger.warning("SkillHub 安装不可用: %s", str(exc.detail)[:200])
            raise HTTPException(status_code=502, detail=exc.detail) from exc
        except SkillServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    card = await get_product_repository().get("hub_cards", card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="hub card not found")
    name = (payload or {}).get("name") or card.get("name") or card_id
    existing = await get_product_repository().list(
        SKILL, filters={"user_id": operator, "name": name}
    )
    if existing:
        raise HTTPException(status_code=409, detail="skill already exists")
    item = {
        "id": new_id(),
        "user_id": operator,
        "name": name,
        "description": card.get("description", ""),
        "markdown": card.get("markdown", ""),
        "hub_id": hub_id,
        "card_id": card_id,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(SKILL, item)
    return item


@router.get("/hub/mcp/{hub_id}/cards")
async def list_mcp_cards(hub_id: str, q: str = "", limit: int = 20) -> dict[str, Any]:
    # SDK 无 MCP Hub 目录，始终走平台实现
    cards = await get_product_repository().list(
        "hub_cards", filters={"hub_id": hub_id, "card_type": "mcp"}
    )
    if q:
        cards = [c for c in cards if q.lower() in str(c.get("name", "")).lower()]
    return {"items": cards[:limit], "total": len(cards)}


@router.post("/hub/mcp/{hub_id}/cards/{card_id}/install", status_code=201)
async def install_mcp_card(
    hub_id: str,
    card_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    operator = current_user(request)
    card = await get_product_repository().get("hub_cards", card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="hub card not found")
    name = payload.get("name") or card.get("name") or card_id
    existing = await get_product_repository().list(
        MCP, filters={"user_id": operator, "name": name}
    )
    if existing:
        raise HTTPException(status_code=409, detail="mcp already exists")
    item = {
        "id": new_id(),
        "user_id": operator,
        "name": name,
        "display_name": card.get("display_name", ""),
        "description": card.get("description", ""),
        "enabled": True,
        "hub_id": hub_id,
        "card_id": card_id,
        "version": card.get("version"),
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(MCP, item)
    return _platform_mcp_view(item)
