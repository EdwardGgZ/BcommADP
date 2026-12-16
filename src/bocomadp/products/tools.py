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


def _skill_hub_card_view(item: dict[str, Any]) -> dict[str, Any]:
    """把 SDK SkillHub 卡片转换为技能页面直接消费的契约。"""
    code = item.get("skillCode") or item.get("slug") or item.get("name") or ""
    versions = item.get("versions") or []
    latest = next(
        (version for version in versions if version.get("latest")), {}
    )
    return {
        "cardId": code,
        "skillCode": code,
        "slug": item.get("slug") or code,
        "name": code,
        "displayName": item.get("displayName") or code,
        "summary": item.get("summary") or item.get("displayDescription", ""),
        "description": item.get("description", ""),
        "labels": item.get("labels") or [],
        "downloadCount": item.get("downloadCount", 0),
        "starCount": item.get("starCount", 0),
        "ratingAvg": item.get("ratingAvg", 0),
        "publisherName": item.get("developerName", ""),
        "namespace": item.get("namespaceName", ""),
        "version": latest.get("version") or item.get("version", ""),
        "headlineVersion": {"version": latest.get("version") or item.get("version", "")},
        "publishedVersion": {"version": latest.get("version") or item.get("version", "")},
    }


def _extract_skill_hub_cards(result: Any) -> tuple[list[dict[str, Any]], int]:
    """兼容 SDK 原生 EAGP 信封与平台列表契约。"""
    if isinstance(result, dict):
        body = result.get("RSP_BODY")
        if isinstance(body, dict) and isinstance(body.get("result"), dict):
            payload = body["result"]
            cards = payload.get("list") or []
            total = (payload.get("pageCond") or {}).get("total", len(cards))
            return [c for c in cards if isinstance(c, dict)], int(total)
        cards = result.get("items") or result.get("skills") or []
        return [c for c in cards if isinstance(c, dict)], int(
            result.get("total", len(cards))
        )
    return [], 0


def _extract_skill_hub_content(result: Any) -> str:
    """把 SDK 原生 EAGP 信封中的 SKILL.md 正文转成平台 markdown 字段。"""
    if isinstance(result, dict):
        body = result.get("RSP_BODY")
        if isinstance(body, dict):
            raw = body.get("result")
            if isinstance(raw, dict):
                raw = raw.get("content") or raw.get("skillMd") or raw.get("markdown")
            if isinstance(raw, str):
                return raw
        raw = result.get("markdown") or result.get("content")
        if isinstance(raw, str):
            return raw
    return ""


def _skill_hub_failure(result: Any) -> str:
    """读取 EAGP 信封中的业务失败信息；空串表示成功。"""
    if not isinstance(result, dict):
        return ""
    head = result.get("RSP_HEAD")
    if isinstance(head, dict):
        success = str(head.get("TRAN_SUCCESS", "1"))
        if success not in ("1", "true", "True"):
            body = result.get("RSP_BODY")
            detail = head.get("TRAN_MSG") or head.get("TRAN_MESSAGE")
            if isinstance(body, dict):
                detail = detail or body.get("errorMsg") or body.get("error")
            return str(detail or "技能市场返回业务失败")
    body = result.get("RSP_BODY")
    if isinstance(body, dict):
        detail = body.get("errorMsg") or body.get("error")
        if detail:
            return str(detail)
    return ""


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
    q: str = "",
    page: int = 1,
    size: int = 20,
    label: str = "",
    sort: str = "",
) -> dict[str, Any]:
    """分页返回技能卡片；筛选条件透传给 SDK 的上游查询参数。"""
    page = max(page, 1)
    if get_backend("skill_hub") == "sdk":
        payload: dict[str, Any] = {"keyword": q, "page": page, "size": size}
        if label:
            payload["labelSlugs"] = label
        if sort:
            payload["sort"] = sort
        try:
            result = await _client().list_skill_hub(payload)
        except ManageClientError as exc:
            detail = str(exc.detail)[:200]
            logger.warning("SkillHub 不可用，降级为空列表: %s", detail)
            return {"items": [], "total": 0, "degraded": True, "detail": detail}
        failure = _skill_hub_failure(result)
        if failure:
            detail = failure[:200]
            logger.warning("SkillHub 业务失败，降级为空列表: %s", detail)
            return {"items": [], "total": 0, "degraded": True, "detail": detail}
        raw_cards, total = _extract_skill_hub_cards(result)
        cards = [_skill_hub_card_view(card) for card in raw_cards]
        return {"items": cards, "total": total, "degraded": False}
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
async def get_skill_card(hub_id: str, card_id: str) -> dict[str, Any]:
    if get_backend("skill_hub") == "sdk":
        try:
            result = await _client().get_skill_hub_content({"name": card_id})
            return {
                "skillCode": card_id,
                "markdown": _extract_skill_hub_content(result),
            }
        except ManageClientError as exc:
            logger.warning("SkillHub 详情不可用: %s", str(exc.detail)[:200])
            raise HTTPException(status_code=502, detail=exc.detail) from exc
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
            body = payload or {}
            installed = await _client().install_skill_from_hub(
                {
                    "code": card_id,
                    "skillName": body.get("name", card_id),
                    "description": body.get("description", ""),
                }
            )
            item = installed.get("item") if isinstance(installed, dict) else None
            return {"success": True, "skill": _sdk_skill_view(item or installed)}
        except ManageClientError as exc:
            logger.warning("SkillHub 安装不可用: %s", str(exc.detail)[:200])
            raise HTTPException(status_code=502, detail=exc.detail) from exc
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
    return {"items": cards[:limit], "total": len(cards)}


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
