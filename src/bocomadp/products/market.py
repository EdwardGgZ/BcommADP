"""平台侧智能体市场/审批/模板（SDK 无此能力，借鉴原平台 market/template）。

发布→审核→上架的状态流与模板 CRUD 由平台承载；智能体本体仍存于 SDK，
市场记录仅引用 agent_code，不复制配置。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from ..config import SdkAdapterSettings
from ..sdk.manage_client import ManageClient, ManageClientError
from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api", tags=["platform-market"])
MARKET = "market_agents"
REVIEWS = "market_reviews"
TEMPLATES = "templates"
CATEGORIES = "template_categories"


def _view(record: dict[str, Any]) -> dict[str, Any]:
    payload = dict(record.get("payload") or {})
    return {
        "id": record["id"],
        "agent_code": record.get("agent_code", ""),
        "status": record.get("status", "draft"),
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        **payload,
    }


def _review_view(record: dict[str, Any]) -> dict[str, Any]:
    payload = dict(record.get("payload") or {})
    return {
        "id": record["id"],
        "agent_code": record.get("agent_code", ""),
        "status": record.get("status", "pending"),
        "created_at": record.get("created_at"),
        **payload,
    }


# ── 市场列表 ────────────────────────────────────────────────────

@router.get("/agent/market")
async def list_market(
    status: str | None = None, keyword: str = "", limit: int = 20, offset: int = 0
) -> dict[str, Any]:
    records = await get_product_repository().list(
        MARKET, filters={"status": status} if status else None
    )
    if keyword:
        records = [
            r for r in records
            if keyword.lower() in str((r.get("payload") or {}).get("name", "")).lower()
        ]
    return {
        "items": [_view(r) for r in records[offset:offset + limit]],
        "total": len(records),
    }


@router.get("/agent/market/featured")
async def featured_agents() -> dict[str, Any]:
    records = await get_product_repository().list(MARKET, filters={"status": "published"})
    return {"items": [_view(r) for r in records[:10]], "total": len(records)}


@router.get("/agent/market/tags")
async def market_tags() -> dict[str, Any]:
    records = await get_product_repository().list(MARKET)
    tags: set[str] = set()
    for record in records:
        tags.update((record.get("payload") or {}).get("tags") or [])
    return {"tags": sorted(tags)}


# ── 发布与审核 ──────────────────────────────────────────────────

@router.post("/agent/market/{agent_code}/publish")
async def publish_agent(agent_code: str, payload: dict[str, Any]) -> dict[str, Any]:
    repo = get_product_repository()
    records = await repo.list(MARKET, filters={"agent_code": agent_code})
    data = {
        "name": payload.get("name", ""),
        "description": payload.get("description", ""),
        "tags": payload.get("tags") or [],
        "user_id": str(payload.get("user_id") or "admin"),
        "updated_at": now_iso(),
    }
    if records:
        record = await repo.update(
            MARKET, records[0]["id"], {"payload": data, "status": "reviewing"}
        )
    else:
        record = {
            "id": new_id(),
            "user_id": data["user_id"],
            "agent_code": agent_code,
            "status": "reviewing",
            "payload": data,
            "created_at": now_iso(),
            "updated_at": now_iso(),
        }
        await repo.insert(MARKET, record)
    review = {
        "id": new_id(),
        "user_id": data["user_id"],
        "agent_code": agent_code,
        "status": "pending",
        "payload": {"reviewer": "", "comment": ""},
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await repo.insert(REVIEWS, review)
    return _view(record)


@router.get("/agent/market/reviews")
async def list_reviews(status: str | None = None) -> dict[str, Any]:
    records = await get_product_repository().list(
        REVIEWS, filters={"status": status} if status else None
    )
    return {"items": [_review_view(r) for r in records], "total": len(records)}


@router.get("/agent/market/reviews/counts")
async def review_counts() -> dict[str, Any]:
    records = await get_product_repository().list(REVIEWS)
    counts = {
        "pending": 0,
        "approved": 0,
        "rejected": 0,
        "all": len(records),
    }
    for record in records:
        status = record.get("status")
        if status in counts:
            counts[status] += 1
    return {"status_counts": counts}


@router.get("/agent/market/reviews/{agent_code}")
async def get_review(agent_code: str) -> dict[str, Any]:
    records = await get_product_repository().list(REVIEWS, filters={"agent_code": agent_code})
    if not records:
        raise HTTPException(status_code=404, detail="review not found")
    return _review_view(records[0])


async def _decide(review_id: str, decision: str) -> dict[str, Any]:
    repo = get_product_repository()
    review = await repo.get(REVIEWS, review_id)
    if review is None:
        raise HTTPException(status_code=404, detail="review not found")
    await repo.update(REVIEWS, review_id, {"status": decision, "updated_at": now_iso()})
    markets = await repo.list(MARKET, filters={"agent_code": review["agent_code"]})
    if markets:
        await repo.update(
            MARKET,
            markets[0]["id"],
            {"status": "published" if decision == "approved" else "rejected"},
        )
    if decision == "approved":
        try:
            await ManageClient(SdkAdapterSettings.from_env()).update_agent(
                review["agent_code"], {"status": 1}
            )
        except ManageClientError as exc:
            raise HTTPException(status_code=502, detail=exc.detail) from exc
    return {"success": True, "status": decision}


@router.post("/agent/market/reviews/{review_id}/approve")
async def approve_review(review_id: str) -> dict[str, Any]:
    return await _decide(review_id, "approved")


@router.post("/agent/market/reviews/{review_id}/reject")
async def reject_review(review_id: str) -> dict[str, Any]:
    return await _decide(review_id, "rejected")


@router.put("/agent/market/{agent_code}")
async def update_market_agent(
    agent_code: str, payload: dict[str, Any]
) -> dict[str, Any]:
    repo = get_product_repository()
    records = await repo.list(MARKET, filters={"agent_code": agent_code})
    if not records:
        raise HTTPException(status_code=404, detail="market agent not found")
    updated = await repo.update(
        MARKET, records[0]["id"],
        {"payload": payload, "updated_at": now_iso()},
    )
    return _view(updated or records[0])


@router.delete("/agent/market/{agent_code}", status_code=204)
async def unpublish_agent(agent_code: str) -> None:
    repo = get_product_repository()
    for record in await repo.list(MARKET, filters={"agent_code": agent_code}):
        await repo.delete(MARKET, record["id"])


# ── 模板 ────────────────────────────────────────────────────────

@router.get("/agent/template")
async def list_templates(
    pageNum: int = 1, pageSize: int = 20, category: str | None = None
) -> dict[str, Any]:
    records = await get_product_repository().list(TEMPLATES)
    if category:
        records = [r for r in records if (r.get("payload") or {}).get("category") == category]
    start = (pageNum - 1) * pageSize
    return {
        "items": [_view(r) for r in records[start:start + pageSize]],
        "total": len(records),
    }


@router.get("/agent/template/categories")
async def list_categories() -> dict[str, Any]:
    records = await get_product_repository().list(CATEGORIES)
    return {"items": [_view(r) for r in records], "total": len(records)}


@router.get("/agent/template/{template_id}")
async def get_template(template_id: str) -> dict[str, Any]:
    record = await get_product_repository().get(TEMPLATES, template_id)
    if record is None:
        raise HTTPException(status_code=404, detail="template not found")
    return _view(record)


@router.post("/agent/template", status_code=201)
async def create_template(payload: dict[str, Any]) -> dict[str, Any]:
    record = {
        "id": new_id(),
        "user_id": str(payload.get("user_id") or "admin"),
        "payload": payload,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(TEMPLATES, record)
    return _view(record)


@router.put("/agent/template/{template_id}")
async def update_template(
    template_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    repo = get_product_repository()
    updated = await repo.update(TEMPLATES, template_id, {"payload": payload})
    if updated is None:
        raise HTTPException(status_code=404, detail="template not found")
    return _view(updated)


@router.delete("/agent/template/{template_id}", status_code=204)
async def delete_template(template_id: str) -> None:
    if not await get_product_repository().delete(TEMPLATES, template_id):
        raise HTTPException(status_code=404, detail="template not found")
