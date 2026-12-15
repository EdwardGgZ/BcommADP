"""平台侧智能体市场/审批/模板（SDK 无此能力，借鉴原平台 market/template）。

- 市场名单 ``platform_market_agents``：只有 ``status=published`` 的智能体才在市场
  展示；未审核/驳回/重新发布待审中的记录不对外暴露。
- 发布 = 提交审批（``platform_market_reviews``，一智能体一类型一条记录）：
  owner 提交 → 审批人（reviewer 角色）通过后才上架，驳回须带理由。
- 审批通过只改市场状态，不触碰 SDK 运行态字段。
- 智能体本体仍存于 SDK，市场记录仅引用 agent_code，不复制配置。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from ..config import SdkAdapterSettings
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError
from .identity import current_user, require_reviewer
from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api", tags=["platform-market"])
MARKET = "market_agents"
REVIEWS = "market_reviews"
TEMPLATES = "templates"
CATEGORIES = "template_categories"

REVIEW_TYPE_PUBLISH = "publish"
REVIEW_TYPE_DELETE = "delete"
REVIEW_TYPES = (REVIEW_TYPE_PUBLISH, REVIEW_TYPE_DELETE)
STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
MARKET_PUBLISHED = "published"
MARKET_REVIEWING = "reviewing"
MARKET_REJECTED = "rejected"


def _service() -> AgentService:
    return AgentService(ManageClient(SdkAdapterSettings.from_env()))


async def _load_agent(
    agent_code: str, service: AgentService | None = None
) -> dict[str, Any]:
    try:
        return await (service or _service()).get_agent(agent_code)
    except ManageClientError as exc:
        if exc.status_code == 404:
            raise HTTPException(
                status_code=404, detail=f"智能体不存在：{agent_code}"
            ) from exc
        raise HTTPException(status_code=502, detail=exc.detail) from exc
    except AgentServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
        "review_type": record.get("review_type", REVIEW_TYPE_PUBLISH),
        "status": record.get("status", STATUS_PENDING),
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        **payload,
    }


_MARKET_TO_PUBLISH_STATUS = {
    MARKET_PUBLISHED: "approved",
    MARKET_REVIEWING: "pending",
    MARKET_REJECTED: "rejected",
    "draft": "not_submitted",
}
_REVIEW_TO_PUBLISH_STATUS = {
    STATUS_PENDING: "pending",
    STATUS_APPROVED: "approved",
    STATUS_REJECTED: "rejected",
}


async def attach_publish_state(items: list[dict[str, Any]]) -> None:
    """给智能体视图批量附带发布/删除状态与发布档案（原地填充）。

    状态取值对齐原平台前端：``not_submitted`` / ``pending`` / ``approved`` /
    ``rejected``；``delete_status`` 仅在有在途删除申请时为 ``pending``。
    """
    if not items:
        return
    codes = {str(item.get("agent_code") or "") for item in items}
    repo = get_product_repository()
    market_by_code = {
        str(record.get("agent_code") or ""): record
        for record in await repo.list(MARKET)
        if record.get("agent_code") in codes
    }
    publish_reviews = await repo.list(
        REVIEWS, filters={"review_type": REVIEW_TYPE_PUBLISH}
    )
    publish_by_code = {
        str(record.get("agent_code") or ""): record
        for record in publish_reviews
        if record.get("agent_code") in codes
    }
    delete_pending = {
        str(record.get("agent_code") or "")
        for record in await repo.list(
            REVIEWS, filters={"review_type": REVIEW_TYPE_DELETE}
        )
        if record.get("agent_code") in codes
        and record.get("status") == STATUS_PENDING
    }
    for item in items:
        code = str(item.get("agent_code") or "")
        market = market_by_code.get(code)
        review = publish_by_code.get(code)
        if market is not None:
            status = _MARKET_TO_PUBLISH_STATUS.get(
                str(market.get("status") or ""), "not_submitted"
            )
        elif review is not None:
            status = _REVIEW_TO_PUBLISH_STATUS.get(
                str(review.get("status") or ""), "not_submitted"
            )
        else:
            status = "not_submitted"
        item["publish_status"] = status
        if code in delete_pending:
            item["delete_status"] = STATUS_PENDING
        source: dict[str, Any] | None = None
        if market is not None:
            source = market.get("payload") or {}
        elif review is not None:
            source = review.get("payload") or {}
        if source is not None:
            item["publish_info"] = {
                "department": source.get("department", ""),
                "system_name": source.get("system_name", ""),
                "tag": source.get("tag", ""),
                "description": source.get("publish_description")
                or source.get("description", ""),
            }
        if review is not None:
            review_payload = review.get("payload") or {}
            item["reviewer"] = review_payload.get("reviewer", "")
            item["reviewed_at"] = review_payload.get("reviewed_at", "")
            if review.get("status") in (STATUS_APPROVED, STATUS_REJECTED):
                item["review_reason"] = review_payload.get("reason", "")


_AGENT_SCOPED_DOMAINS: tuple[str, ...] = (
    "market_agents",
    "market_reviews",
    "agent_configs",
    "agent_credentials",
    "schedules",
    "teams",
    "team_members",
    "concurrency_limits",
)


async def purge_agent_records(agent_code: str) -> None:
    """真删智能体后清理平台侧关联记录，避免残留待办或旧配置。"""
    repo = get_product_repository()
    for domain in _AGENT_SCOPED_DOMAINS:
        for record in await repo.list(domain, filters={"agent_code": agent_code}):
            await repo.delete(domain, record["id"])
    for record in await repo.list("team_members"):
        if (record.get("payload") or {}).get("member_agent_code") == agent_code:
            await repo.delete("team_members", record["id"])


async def delete_agent_with_review(agent_code: str, *, operator: str) -> None:
    """按发布状态分流删除（对齐原平台 ``DELETE /agent/{id}``）。

    - 删除审批在途：幂等返回；
    - 发布审批在途：409，不能删除；
    - 已上架（或发布审批已通过）：不真删，写 ``review_type=delete`` 待审；
    - 其余（未提交/驳回）：直接真删 SDK 智能体并清理平台关联记录。
    """
    service = _service()
    await _load_agent(agent_code, service=service)
    repo = get_product_repository()
    reviews = await repo.list(REVIEWS, filters={"agent_code": agent_code})
    delete_review = next(
        (r for r in reviews if r.get("review_type") == REVIEW_TYPE_DELETE), None
    )
    publish_review = next(
        (r for r in reviews if r.get("review_type") == REVIEW_TYPE_PUBLISH), None
    )
    if delete_review is not None and delete_review.get("status") == STATUS_PENDING:
        return
    if publish_review is not None and publish_review.get("status") == STATUS_PENDING:
        raise HTTPException(
            status_code=409, detail="智能体正在发布审批中，不能删除。"
        )
    markets = await repo.list(MARKET, filters={"agent_code": agent_code})
    published = any(m.get("status") == MARKET_PUBLISHED for m in markets)
    publish_approved = (
        publish_review is not None
        and publish_review.get("status") == STATUS_APPROVED
    )
    if published or publish_approved:
        source: dict[str, Any] = {}
        if markets:
            source = markets[0].get("payload") or {}
        elif publish_review is not None:
            source = publish_review.get("payload") or {}
        review_payload = {
            "applicant": operator,
            "name": source.get("name") or agent_code,
            "description": source.get("description", ""),
            "department": source.get("department", ""),
            "system_name": source.get("system_name", ""),
            "tag": source.get("tag", ""),
            "publish_description": source.get("publish_description", ""),
            "reason": "",
            "reviewer": "",
            "reviewed_at": "",
        }
        if delete_review is not None:
            await repo.update(
                REVIEWS,
                delete_review["id"],
                {"status": STATUS_PENDING, "payload": review_payload},
            )
        else:
            await repo.insert(REVIEWS, {
                "id": new_id(),
                "user_id": operator,
                "agent_code": agent_code,
                "review_type": REVIEW_TYPE_DELETE,
                "status": STATUS_PENDING,
                "payload": review_payload,
                "created_at": now_iso(),
                "updated_at": now_iso(),
            })
        return
    try:
        await service.delete_agent(agent_code)
    except ManageClientError as exc:
        if exc.status_code != 404:
            raise HTTPException(status_code=502, detail=exc.detail) from exc
    except AgentServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await purge_agent_records(agent_code)


# ── 市场列表 ────────────────────────────────────────────────────

@router.get("/agent/market")
async def list_market(
    status: str | None = None, keyword: str = "", limit: int = 20, offset: int = 0
) -> dict[str, Any]:
    """市场列表：默认只返回已上架；管理侧查状态映射传 status=all。"""
    effective = None if status == "all" else (status or MARKET_PUBLISHED)
    records = await get_product_repository().list(
        MARKET, filters={"status": effective} if effective else None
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
    records = await get_product_repository().list(
        MARKET, filters={"status": MARKET_PUBLISHED}
    )
    return {"items": [_view(r) for r in records[:10]], "total": len(records)}


@router.get("/agent/market/tags")
async def market_tags() -> dict[str, Any]:
    records = await get_product_repository().list(
        MARKET, filters={"status": MARKET_PUBLISHED}
    )
    tags: set[str] = set()
    for record in records:
        tags.update((record.get("payload") or {}).get("tags") or [])
    return {"tags": sorted(tags)}


# ── 发布与审核 ──────────────────────────────────────────────────

def _publish_profile(payload: dict[str, Any]) -> dict[str, str]:
    """提取发布弹窗的审批档案四项（部门/系统/业务条线/说明），全必填。"""
    profile = {
        "department": str(payload.get("department") or "").strip(),
        "system_name": str(payload.get("system_name") or "").strip(),
        "tag": str(payload.get("tag") or "").strip(),
        "publish_description": str(
            payload.get("publish_description")
            or payload.get("description")
            or payload.get("remark")
            or ""
        ).strip(),
    }
    if not all(profile.values()):
        raise HTTPException(
            status_code=422,
            detail="发布信息不完整：部门、系统、业务条线、说明均为必填项",
        )
    return profile


@router.post("/agent/market/{agent_code}/publish")
async def publish_agent(
    agent_code: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    """发布 = 提交审批；仅创建者（owner）可提交，审批通过后才上架。"""
    operator = current_user(request)
    agent = await _load_agent(agent_code)
    owner = str(agent.get("createdBy") or agent.get("created_by") or "").strip()
    if owner != operator:
        raise HTTPException(
            status_code=403, detail="只有智能体创建者可以发布/撤回发布"
        )
    profile = _publish_profile(payload)
    applicant = str(payload.get("user_name") or operator).strip()
    name = str(agent.get("name") or agent_code)
    description = str(agent.get("description") or "")
    repo = get_product_repository()

    market_payload = {
        "name": name,
        "description": description,
        "applicant": applicant,
        "department": profile["department"],
        "system_name": profile["system_name"],
        "tag": profile["tag"],
        "tags": [profile["tag"]],
        "publish_description": profile["publish_description"],
        "user_id": operator,
    }
    records = await repo.list(MARKET, filters={"agent_code": agent_code})
    if records:
        # 已在市场或待审中的重新发布：先回到待审（市场默认只展示 published，
        # 未审核的新配置不会继续对外展示）
        record = await repo.update(
            MARKET,
            records[0]["id"],
            {"status": MARKET_REVIEWING, "payload": market_payload},
        )
    else:
        record = {
            "id": new_id(),
            "user_id": operator,
            "agent_code": agent_code,
            "status": MARKET_REVIEWING,
            "payload": market_payload,
            "created_at": now_iso(),
            "updated_at": now_iso(),
        }
        await repo.insert(MARKET, record)

    review_payload = {
        "applicant": applicant,
        "name": name,
        "description": description,
        "department": profile["department"],
        "system_name": profile["system_name"],
        "tag": profile["tag"],
        "publish_description": profile["publish_description"],
        "reason": "",
        "reviewer": "",
        "reviewed_at": "",
    }
    reviews = await repo.list(
        REVIEWS,
        filters={"agent_code": agent_code, "review_type": REVIEW_TYPE_PUBLISH},
    )
    if reviews:
        await repo.update(
            REVIEWS,
            reviews[0]["id"],
            {"status": STATUS_PENDING, "payload": review_payload},
        )
    else:
        await repo.insert(REVIEWS, {
            "id": new_id(),
            "user_id": operator,
            "agent_code": agent_code,
            "review_type": REVIEW_TYPE_PUBLISH,
            "status": STATUS_PENDING,
            "payload": review_payload,
            "created_at": now_iso(),
            "updated_at": now_iso(),
        })
    return _view(record or records[0])


async def _status_counts() -> dict[str, int]:
    counts = {"pending": 0, "approved": 0, "rejected": 0, "all": 0}
    for record in await get_product_repository().list(REVIEWS):
        status = record.get("status")
        if status in counts:
            counts[status] += 1
        counts["all"] += 1
    return counts


@router.get("/agent/market/reviews")
async def list_reviews(
    request: Request,
    status: str | None = None,
    keyword: str | None = None,
    pageNum: int = 1,
    pageSize: int = 10,
) -> dict[str, Any]:
    await require_reviewer(request)
    filters = {"status": status} if status and status != "all" else None
    records = await get_product_repository().list(REVIEWS, filters=filters)
    if keyword:
        kw = keyword.lower()
        records = [
            r for r in records
            if kw in str((r.get("payload") or {}).get("name", "")).lower()
            or kw in str((r.get("payload") or {}).get("applicant", "")).lower()
        ]
    records.sort(
        key=lambda r: str(r.get("updated_at") or r.get("created_at") or ""),
        reverse=True,
    )
    total = len(records)
    page = max(pageNum, 1)
    size = max(pageSize, 1)
    start = (page - 1) * size
    return {
        "reviews": [_review_view(r) for r in records[start:start + size]],
        "total": total,
        "status_counts": await _status_counts(),
    }


@router.get("/agent/market/reviews/counts")
async def review_counts(request: Request) -> dict[str, Any]:
    await require_reviewer(request)
    return {"status_counts": await _status_counts()}


@router.get("/agent/market/reviews/{agent_code}")
async def get_review(
    agent_code: str, review_type: str = REVIEW_TYPE_PUBLISH
) -> dict[str, Any]:
    if review_type not in REVIEW_TYPES:
        raise HTTPException(status_code=422, detail="review_type 仅支持 publish / delete")
    records = await get_product_repository().list(
        REVIEWS, filters={"agent_code": agent_code, "review_type": review_type}
    )
    if not records:
        raise HTTPException(status_code=404, detail="review not found")
    data = _review_view(records[0])
    try:
        agent = await _service().get_agent(agent_code)
        data["name"] = agent.get("name") or data.get("name", agent_code)
        data["description"] = agent.get("description") or data.get("description", "")
    except (ManageClientError, AgentServiceError):
        # 智能体已删除时保留审批快照展示
        pass
    return data


async def _decide(
    agent_code: str,
    review_type: str,
    decision: str,
    reason: str,
    reviewer: str,
) -> dict[str, Any]:
    if review_type not in REVIEW_TYPES:
        raise HTTPException(status_code=422, detail="review_type 仅支持 publish / delete")
    repo = get_product_repository()
    reviews = await repo.list(
        REVIEWS, filters={"agent_code": agent_code, "review_type": review_type}
    )
    if not reviews:
        raise HTTPException(status_code=404, detail="审批记录不存在")
    review = reviews[0]
    if review.get("status") != STATUS_PENDING:
        raise HTTPException(status_code=409, detail="该申请已办结，不能重复审批")
    review_payload = dict(review.get("payload") or {})
    review_payload.update({
        "reviewer": reviewer,
        "reason": reason,
        "reviewed_at": now_iso(),
    })
    await repo.update(
        REVIEWS, review["id"], {"status": decision, "payload": review_payload}
    )
    markets = await repo.list(MARKET, filters={"agent_code": agent_code})
    if review_type == REVIEW_TYPE_PUBLISH:
        target = MARKET_PUBLISHED if decision == STATUS_APPROVED else MARKET_REJECTED
        if markets:
            await repo.update(MARKET, markets[0]["id"], {"status": target})
        elif decision == STATUS_APPROVED:
            await repo.insert(MARKET, {
                "id": new_id(),
                "user_id": review.get("user_id", ""),
                "agent_code": agent_code,
                "status": target,
                "payload": {
                    "name": review_payload.get("name", agent_code),
                    "description": review_payload.get("description", ""),
                    "applicant": review_payload.get("applicant", ""),
                    "department": review_payload.get("department", ""),
                    "system_name": review_payload.get("system_name", ""),
                    "tag": review_payload.get("tag", ""),
                    "tags": [review_payload["tag"]] if review_payload.get("tag") else [],
                    "publish_description": review_payload.get("publish_description", ""),
                },
                "created_at": now_iso(),
                "updated_at": now_iso(),
            })
    elif decision == STATUS_APPROVED:
        # 删除审批通过才真删：先删 SDK 智能体，再清市场与审批等平台记录
        try:
            await _service().delete_agent(agent_code)
        except ManageClientError as exc:
            if exc.status_code != 404:
                raise HTTPException(status_code=502, detail=exc.detail) from exc
        except AgentServiceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await purge_agent_records(agent_code)
    return {"success": True, "status": decision}


@router.post("/agent/market/reviews/{agent_code}/approve")
async def approve_review(
    agent_code: str,
    request: Request,
    payload: dict[str, Any] | None = None,
    review_type: str = REVIEW_TYPE_PUBLISH,
) -> dict[str, Any]:
    reviewer = await require_reviewer(request)
    reason = str((payload or {}).get("reason") or "").strip()
    return await _decide(agent_code, review_type, STATUS_APPROVED, reason, reviewer)


@router.post("/agent/market/reviews/{agent_code}/reject")
async def reject_review(
    agent_code: str,
    request: Request,
    payload: dict[str, Any] | None = None,
    review_type: str = REVIEW_TYPE_PUBLISH,
) -> dict[str, Any]:
    reviewer = await require_reviewer(request)
    reason = str((payload or {}).get("reason") or "").strip()
    if not reason:
        raise HTTPException(status_code=422, detail="驳回时必须填写驳回原因")
    return await _decide(agent_code, review_type, STATUS_REJECTED, reason, reviewer)


@router.put("/agent/market/{agent_code}")
async def update_market_agent(
    agent_code: str, payload: dict[str, Any]
) -> dict[str, Any]:
    repo = get_product_repository()
    records = await repo.list(
        MARKET, filters={"agent_code": agent_code, "status": MARKET_PUBLISHED}
    )
    if not records:
        raise HTTPException(status_code=404, detail="market agent not found")
    updated = await repo.update(
        MARKET, records[0]["id"], {"payload": payload}
    )
    return _view(updated or records[0])


@router.delete("/agent/market/{agent_code}", status_code=204)
async def unpublish_agent(agent_code: str) -> None:
    """下架：仅移出市场名单，审批记录保留。"""
    repo = get_product_repository()
    for record in await repo.list(
        MARKET, filters={"agent_code": agent_code, "status": MARKET_PUBLISHED}
    ):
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
