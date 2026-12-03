"""平台侧 MCP / Skill / Hub 能力门面。

默认代理 SDK 原生能力（``/api/config/skills``、``/api/config/mcp-tools``、
``/api/manage/*``、``/api/skill/jiaoxin/*``）。仅当能力开关切到
``platform`` 或 SDK 缺失该能力（MCP Hub 目录）时，才走平台自建存储。

切换方式：``BOCOMADP_CAPABILITY_SKILL/MCP/SKILL_HUB=platform`` 或
``PATCH /platform/capabilities/{name}``。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException

from ..capabilities import get_backend
from ..config import SdkAdapterSettings
from ..sdk.manage_client import ManageClient, ManageClientError
from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api", tags=["platform-tools"])
logger = logging.getLogger("bocomadp.products.tools")

MCP = "mcps"
SKILL = "skills"


def _client() -> ManageClient:
    return ManageClient(SdkAdapterSettings.from_env())


def _as_http_error(exc: ManageClientError) -> HTTPException:
    return HTTPException(status_code=502, detail=exc.detail)


def _sdk_skill_view(item: dict[str, Any]) -> dict[str, Any]:
    """兼容 manage 资源（skillCode/status=1）与 config 视图（skillName/ONLINE）。"""
    code = item.get("skillCode") or item.get("skillName") or ""
    raw_status = item.get("status")
    enabled = raw_status == 1 or raw_status == "ONLINE"
    return {
        "id": code,
        "name": code,
        "displayName": item.get("displayName") or item.get("skillName") or code,
        "description": item.get("description", ""),
        "status": "ONLINE" if enabled else "OFFLINE",
        "enabled": enabled,
        "mcpTools": item.get("tools") or item.get("mcpTools") or [],
        "version": item.get("version"),
        "skillDir": item.get("skillDir"),
        "source": item.get("source") or "sdk",
    }


def _sdk_mcp_view(item: dict[str, Any]) -> dict[str, Any]:
    """兼容 manage 资源（toolCode/toolConfig）与 config 视图（toolName/serverUrl）。"""
    code = item.get("toolCode") or item.get("toolName") or ""
    raw_status = item.get("status")
    enabled = raw_status == 1 or raw_status == "ONLINE"
    config = item.get("toolConfig") or {}
    return {
        "id": code,
        "name": code,
        "displayName": item.get("displayName") or item.get("toolName") or code,
        "description": item.get("description", ""),
        "enabled": enabled,
        "isStateful": bool(config.get("isStateful", False)),
        "serverUrl": config.get("baseUrl") or item.get("serverUrl", ""),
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


# ── Skill 管理 ──────────────────────────────────────────────────

@router.get("/skill")
async def list_skills() -> dict[str, Any]:
    if get_backend("skill") == "sdk":
        try:
            result = await _client().list_skills()
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        items = (result.get("items") or []) if isinstance(result, dict) else result
        total = result.get("total", len(items)) if isinstance(result, dict) else len(items)
        return {"items": [_sdk_skill_view(i) for i in items], "total": total}
    items = await get_product_repository().list(SKILL)
    return {"items": items, "total": len(items)}


@router.get("/skill/{skill_id}")
async def get_skill(skill_id: str) -> dict[str, Any]:
    if get_backend("skill") == "sdk":
        try:
            item = await _client().get_resource("skills", skill_id)
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        return _sdk_skill_view(item)
    item = await get_product_repository().get(SKILL, skill_id)
    if item is None:
        raise HTTPException(status_code=404, detail="skill not found")
    return item


@router.delete("/skill/{skill_id}", status_code=204)
async def delete_skill(skill_id: str) -> None:
    if get_backend("skill") == "sdk":
        try:
            await _client().delete_resource("skills", skill_id)
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        return
    if not await get_product_repository().delete(SKILL, skill_id):
        raise HTTPException(status_code=404, detail="skill not found")


# ── MCP 管理 ────────────────────────────────────────────────────

@router.get("/mcps")
async def list_mcps() -> dict[str, Any]:
    if get_backend("mcp") == "sdk":
        try:
            result = await _client().list_tools()
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        items = (result.get("items") or []) if isinstance(result, dict) else result
        total = result.get("total", len(items)) if isinstance(result, dict) else len(items)
        return {"items": [_sdk_mcp_view(i) for i in items], "total": total}
    items = await get_product_repository().list(MCP)
    return {"items": [_platform_mcp_view(i) for i in items], "total": len(items)}


@router.get("/mcp")
async def list_mcp_legacy() -> list[dict[str, Any]]:
    result = await list_mcps()
    return result["items"]


@router.get("/mcp/{mcp_id}")
async def get_mcp(mcp_id: str) -> dict[str, Any]:
    if get_backend("mcp") == "sdk":
        try:
            item = await _client().get_resource("tools", mcp_id)
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        return _sdk_mcp_view(item)
    item = await get_product_repository().get(MCP, mcp_id)
    if item is None:
        raise HTTPException(status_code=404, detail="mcp not found")
    return _platform_mcp_view(item)


@router.patch("/mcp/{mcp_id}")
async def update_mcp(mcp_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    if get_backend("mcp") == "sdk":
        try:
            item = await _client().update_resource("tools", mcp_id, payload=payload)
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        return _sdk_mcp_view(item) if isinstance(item, dict) else item
    item = await get_product_repository().get(MCP, mcp_id)
    if item is None:
        raise HTTPException(status_code=404, detail="mcp not found")
    changes = {k: payload[k] for k in ("name", "enabled", "values") if k in payload}
    if "display_name" in payload:
        changes["display_name"] = payload["display_name"]
    updated = await get_product_repository().update(MCP, mcp_id, changes)
    return _platform_mcp_view(updated or item)


@router.delete("/mcp/{mcp_id}", status_code=204)
async def delete_mcp(mcp_id: str) -> None:
    if get_backend("mcp") == "sdk":
        try:
            await _client().delete_resource("tools", mcp_id)
        except ManageClientError as exc:
            raise _as_http_error(exc) from exc
        return
    if not await get_product_repository().delete(MCP, mcp_id):
        raise HTTPException(status_code=404, detail="mcp not found")


# ── Hub 目录 ────────────────────────────────────────────────────

@router.get("/hub/skill")
async def list_skill_hubs() -> list[dict[str, Any]]:
    if get_backend("skill_hub") == "sdk":
        return [{"hub_id": "jiaoxin", "display_name": "交心技能市场", "description": "SDK SkillHub"}]
    return [{"hub_id": "local", "display_name": "本地技能 Hub", "description": "平台内置"}]


@router.get("/hub/mcp")
async def list_mcp_hubs() -> list[dict[str, Any]]:
    # SDK 无 MCP Hub 目录，始终走平台实现
    return [{"hub_id": "local", "display_name": "本地 MCP Hub", "description": "平台内置"}]


@router.get("/hub/skill/{hub_id}/cards")
async def list_skill_cards(
    hub_id: str, q: str = "", limit: int = 20
) -> dict[str, Any]:
    if get_backend("skill_hub") == "sdk":
        try:
            result = await _client().list_skill_hub({"keyword": q, "limit": limit})
        except ManageClientError as exc:
            logger.warning("SkillHub 不可用，降级为空列表: %s", str(exc.detail)[:200])
            return {"cards": [], "total": 0}
        cards = result.get("items") or result.get("skills") or result.get("cards") or []
        return {"cards": cards[:limit], "total": result.get("total", len(cards))}
    cards = await get_product_repository().list(
        "hub_cards", filters={"hub_id": hub_id, "card_type": "skill"}
    )
    if q:
        cards = [c for c in cards if q.lower() in str(c.get("name", "")).lower()]
    return {"cards": cards[:limit], "total": len(cards)}


@router.get("/hub/skill/{hub_id}/cards/{card_id}")
async def get_skill_card(hub_id: str, card_id: str) -> dict[str, Any]:
    if get_backend("skill_hub") == "sdk":
        try:
            return await _client().get_skill_hub_content({"skillCode": card_id})
        except ManageClientError as exc:
            logger.warning("SkillHub 详情不可用: %s", str(exc.detail)[:200])
            return {"skillCode": card_id, "content": ""}
    card = await get_product_repository().get("hub_cards", card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="hub card not found")
    return card


@router.post("/hub/skill/{hub_id}/cards/{card_id}/install", status_code=201)
async def install_skill_card(
    hub_id: str, card_id: str, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    if get_backend("skill_hub") == "sdk":
        try:
            return await _client().download_skill_hub(
                {"skillCode": card_id, "hubId": hub_id, **(payload or {})}
            )
        except ManageClientError as exc:
            logger.warning("SkillHub 安装不可用: %s", str(exc.detail)[:200])
            return {"success": False, "message": "技能市场暂不可用"}
    card = await get_product_repository().get("hub_cards", card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="hub card not found")
    item = {
        "id": new_id(),
        "user_id": "admin",
        "name": (payload or {}).get("name") or card.get("name") or card_id,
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
    return {"cards": cards[:limit], "total": len(cards)}


@router.post("/hub/mcp/{hub_id}/cards/{card_id}/install", status_code=201)
async def install_mcp_card(
    hub_id: str, card_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    card = await get_product_repository().get("hub_cards", card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="hub card not found")
    name = payload.get("name") or card.get("name") or card_id
    existing = await get_product_repository().list(MCP)
    if any(item.get("name") == name for item in existing):
        raise HTTPException(status_code=409, detail="mcp already exists")
    item = {
        "id": new_id(),
        "user_id": "admin",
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
