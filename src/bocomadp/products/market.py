"""平台侧智能体市场/审批/模板（SDK 无此能力，借鉴原平台 market/template）。

- 市场名单 ``platform_market_agents``：只有 ``status=published`` 的智能体才在市场
  展示；未审核/驳回/重新发布待审中的记录不对外暴露。
- 发布 = 提交审批（``platform_market_reviews``，一智能体一类型一条记录）：
  owner 提交 → 审批人（reviewer 角色）通过后才上架，驳回须带理由。
- 审批通过只改市场状态，不触碰 SDK 运行态字段。
- 智能体本体仍存于 SDK，市场记录仅引用 agent_code，不复制配置。
"""

from __future__ import annotations

import logging
import secrets
from typing import Any

from fastapi import HTTPException, Request

from ..config import PlatformSettings, SdkAdapterSettings
from ..ids import (
    InvalidAgentCodeError,
    is_builtin_agent,
    normalize_agent_code,
)
from ..scenarios import UNSCOPED_SCENE, generated_agent_code
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError
from .credentials import resolve_agent_scene_code
from .identity import (
    current_user,
    platform_router,
    require_curator,
    require_reviewer,
)
from .orchestration import (
    EXECUTABLE_PATTERNS,
    OrchestrationError,
    OrchestrationService,
    _manage_detail,
)
from .prompt_templates import (
    PromptTemplateError,
    get_agent_prompt_template_id,
    get_prompt_template,
    validate_and_compose,
)
from .store import get_product_repository, new_id, now_iso

logger = logging.getLogger("bocomadp.products.market")

router = platform_router(prefix="/api", tags=["platform-market"])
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
    return AgentService(
        ManageClient(SdkAdapterSettings.from_env()),
        get_product_repository(),
    )


def _version_service():
    from ..storage import get_repository
    from ..versions import AgentVersionService

    return AgentVersionService(
        ManageClient(SdkAdapterSettings.from_env()),
        get_repository(),
    )


async def is_agent_published(agent_code: str) -> bool:
    """智能体是否处于对外正式可用态。

    同时满足：市场名单有 published 行、存在正式对外版本，且当前 SDK 配置
    与该正式版本快照一致。配置变更后未重新发布审批时进入调试态，只能从
    调试窗口访问，外部接口不可直接调用。
    平台内置助手（工作台智能体工厂 / 流程介绍助手）不进入市场发布体系，
    始终按未发布的调试目标处理。
    """
    code = normalize_agent_code(agent_code)
    if is_builtin_agent(code):
        return False
    try:
        records = await get_product_repository().list(
            MARKET, filters={"agent_code": code}
        )
        if not any(
            str(record.get("status") or "") == MARKET_PUBLISHED
            for record in records
        ):
            return False
        service = _version_service()
        if not await service.published_version_no(code):
            return False
        return not await service.is_debug_state(code)
    except Exception:  # noqa: BLE001 - 审批/版本状态查询失败时保守限流
        logger.warning(
            "market: approval lookup failed for %s", code, exc_info=True
        )
        return False


async def is_orchestration_published(intent_type: str) -> bool:
    """编排是否已在市场发布：审批通过即写入 published 市场行。"""
    code = str(intent_type or "").strip()
    if not code:
        return False
    try:
        records = await get_product_repository().list(
            MARKET, filters={"agent_code": code}
        )
        return any(
            str(record.get("status") or "") == MARKET_PUBLISHED
            and str((record.get("payload") or {}).get("target_type") or "agent")
            == "orchestration"
            for record in records
        )
    except Exception:  # noqa: BLE001 - 审批状态查询失败时保守限流
        logger.warning(
            "market: orchestration approval lookup failed for %s",
            code,
            exc_info=True,
        )
        return False


async def is_target_published(target_type: str, target_code: str) -> bool:
    """统一发布态判定：智能体与编排都以市场固定版本为准。"""
    from ..adapters.bocomagent.concurrency.concurrency_target import (
        TARGET_ORCHESTRATION,
    )

    if target_type == TARGET_ORCHESTRATION:
        return await is_orchestration_published(target_code)
    return await is_agent_published(target_code)


async def ensure_default_concurrency(
    agent_code: str,
    operator: str,
    *,
    target_type: str = "agent",
    repository: Any = None,
) -> None:
    """发布通过时落默认并发配置（已有配置不覆盖）。"""
    from ..adapters.bocomagent.concurrency import concurrency_config

    code = normalize_agent_code(agent_code) if target_type == "agent" else str(agent_code or "").strip()
    current = await concurrency_config.get_concurrency(code, target_type=target_type)
    if current.get("configured"):
        return
    await concurrency_config.save_concurrency(
        code,
        {"containers": concurrency_config.default_scene_containers()},
        operator=operator,
        target_type=target_type,
        scene_code=await resolve_agent_scene_code(code, repository=repository),
    )


async def apply_publish_concurrency(
    agent_code: str,
    values: dict[str, int] | None,
    operator: str,
    *,
    target_type: str = "agent",
    repository: Any = None,
) -> None:
    """审批通过后应用并发配置：导入包有值则覆盖，否则落默认。"""
    from ..adapters.bocomagent.concurrency import concurrency_config

    if not values:
        await ensure_default_concurrency(
            agent_code, operator, target_type=target_type, repository=repository
        )
        return
    code = normalize_agent_code(agent_code) if target_type == "agent" else str(agent_code or "").strip()
    await concurrency_config.save_concurrency(
        code,
        values,
        operator=operator,
        target_type=target_type,
        scene_code=await resolve_agent_scene_code(code, repository=repository),
    )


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


async def attach_publish_state(
    items: list[dict[str, Any]], *, code_key: str = "agent_code"
) -> None:
    """给视图批量附带发布/删除状态与发布档案（原地填充）。

    智能体视图以 ``agent_code`` 为键，编排视图以 ``intent_type`` 为键。
    状态取值对齐原平台前端：``not_submitted`` / ``pending`` / ``approved`` /
    ``rejected``；``delete_status`` 仅在有在途删除申请时为 ``pending``。
    """
    if not items:
        return
    codes = {str(item.get(code_key) or "") for item in items}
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
        code = str(item.get(code_key) or "")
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
    "agent_credentials",
    "agent_skills",
    "schedules",
    "agent_prompt_bindings",
)


async def purge_agent_records(agent_code: str) -> None:
    """真删智能体后清理平台记录与运行时资源，避免残留待办或旧配置。

    平台记录按 agent_code 逐域清除；并发真源行按 ``target_type=agent`` +
    ``target_code=agent_code`` 清除。适配层回收运行时状态：两 Redis 并发热层
    + 池缓存，以及 K8s 温池（Pod + 共享 PVC）。失败只记录日志，不阻断删除主流程。
    """
    from ..adapters.bocomagent.concurrency import concurrency_config
    from ..adapters.bocomagent.workspace.workspace_k8s import cleanup_agent_pool

    repo = get_product_repository()
    for domain in _AGENT_SCOPED_DOMAINS:
        for record in await repo.list(domain, filters={"agent_code": agent_code}):
            await repo.delete(domain, record["id"])
    for record in await repo.list(
        "concurrency_limits",
        filters={"target_type": "agent", "target_code": agent_code},
    ):
        await repo.delete("concurrency_limits", record["id"])

    try:
        await concurrency_config.release_runtime(agent_code)
    except Exception:  # noqa: BLE001 - 并发热层回收失败不影响删除
        logger.warning("purge concurrency runtime failed (agent=%s)", agent_code, exc_info=True)
    try:
        await cleanup_agent_pool(agent_code)
    except Exception:  # noqa: BLE001 - K8s 池回收失败不影响删除
        logger.warning("purge k8s pool failed (agent=%s)", agent_code, exc_info=True)


async def attach_orchestration_publish_state(
    items: list[dict[str, Any]],
) -> None:
    """给编排视图附带发布状态与发布档案（复用智能体发布状态口径）。"""
    await attach_publish_state(items, code_key="intent_type")


async def purge_orchestration_records(intent_type: str) -> None:
    """真删编排后清理市场/审批/并发记录与运行时资源。"""
    from ..adapters.bocomagent.concurrency import concurrency_config
    from ..adapters.bocomagent.concurrency.concurrency_target import (
        TARGET_ORCHESTRATION,
        owner_key,
    )
    from ..adapters.bocomagent.workspace.workspace_k8s import cleanup_agent_pool

    repo = get_product_repository()
    for domain in ("market_agents", "market_reviews"):
        for record in await repo.list(domain, filters={"agent_code": intent_type}):
            await repo.delete(domain, record["id"])
    for record in await repo.list(
        "concurrency_limits",
        filters={"target_type": TARGET_ORCHESTRATION, "target_code": intent_type},
    ):
        await repo.delete("concurrency_limits", record["id"])
    owner = owner_key(TARGET_ORCHESTRATION, intent_type)
    try:
        await concurrency_config.release_runtime(owner)
    except Exception:  # noqa: BLE001
        logger.warning(
            "purge orchestration concurrency runtime failed (%s)",
            intent_type, exc_info=True,
        )
    try:
        await cleanup_agent_pool(owner)
    except Exception:  # noqa: BLE001
        logger.warning(
            "purge orchestration k8s pool failed (%s)", intent_type, exc_info=True
        )


def _manage_client() -> ManageClient:
    return ManageClient(SdkAdapterSettings.from_env())


def _orchestration_service() -> OrchestrationService:
    return OrchestrationService(_manage_client(), _service())


def _orchestration_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, OrchestrationError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    if isinstance(exc, PromptTemplateError):
        return HTTPException(status_code=422, detail=exc.as_detail())
    if isinstance(exc, ManageClientError):
        status = exc.status_code if exc.status_code in (400, 404, 409) else 502
        return HTTPException(status_code=status, detail=_manage_detail(exc.detail))
    if isinstance(exc, AgentServiceError):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


async def _ensure_not_in_orchestration(agent_code: str) -> None:
    try:
        refs = await _orchestration_service().find_agent_references(agent_code)
    except (OrchestrationError, ManageClientError, AgentServiceError) as exc:
        raise _orchestration_http_error(exc) from exc
    if refs:
        names = "、".join(
            f"{item['name']}({item['intent_type']})" for item in refs
        )
        raise HTTPException(
            status_code=409,
            detail=f"智能体被编排引用，不能删除：{names}",
        )


async def delete_agent_with_review(agent_code: str, *, operator: str) -> None:
    """按发布状态分流删除（对齐原平台 ``DELETE /agent/{id}``）。

    - 删除审批在途：幂等返回；
    - 发布审批在途：409，不能删除；
    - 已上架（或发布审批已通过）：不真删，写 ``review_type=delete`` 待审；
    - 其余（未提交/驳回）：直接真删 SDK 智能体并清理平台关联记录。
    """
    service = _service()
    agent = await _load_agent(agent_code, service=service)
    from .identity import is_reviewer

    owner = str(agent.get("created_by") or "").strip()
    if owner != operator and not await is_reviewer(operator):
        raise HTTPException(
            status_code=403, detail="当前用户无权删除该智能体。"
        )
    await _ensure_not_in_orchestration(agent_code)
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
    """平台精品：仅返回业务人员精选上架（featured=true）的已发布智能体。"""
    records = await get_product_repository().list(
        MARKET, filters={"status": MARKET_PUBLISHED}
    )
    featured = [
        r for r in records
        if (r.get("payload") or {}).get("featured") is True
    ]
    return {"items": [_view(r) for r in featured], "total": len(featured)}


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


def _developer_publish_enabled() -> bool:
    """生产部署只走导入审批上架，不开放开发者提交发布。"""
    return not PlatformSettings.from_env().is_production


async def _load_publish_target(
    code: str, target_type: str
) -> tuple[str, str, str]:
    """读取发布目标（智能体或编排）的创建者、名称与描述。"""
    if target_type == "orchestration":
        service = _orchestration_service()
        try:
            view = await service.get_orchestration(code, include_all=True)
        except (OrchestrationError, ManageClientError, AgentServiceError) as exc:
            raise _orchestration_http_error(exc) from exc
        return (
            await service.owner_of(code),
            str(view.get("name") or code),
            str(view.get("description") or ""),
        )
    agent = await _load_agent(code)
    return (
        str(agent.get("created_by") or "").strip(),
        str(agent.get("name") or code),
        str(agent.get("description") or ""),
    )


@router.post("/agent/market/{agent_code}/publish")
async def publish_agent(
    agent_code: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    """发布 = 提交审批；仅创建者（owner）可提交，审批通过后才上架。

    智能体与编排走同一发布档案与审批流，由 ``payload.target_type`` 区分目标。
    """
    operator = current_user(request)
    if is_builtin_agent(agent_code):
        raise HTTPException(status_code=403, detail="内置智能体不能发布到市场")
    if not _developer_publish_enabled():
        raise HTTPException(
            status_code=403,
            detail="生产服务不支持开发者提交发布，智能体须经导入审批上架",
        )
    target_type = (
        "orchestration"
        if str(payload.get("target_type") or "") == "orchestration"
        else "agent"
    )
    owner, name, description = await _load_publish_target(agent_code, target_type)
    if owner != operator:
        raise HTTPException(
            status_code=403, detail="只有创建者可以发布/撤回发布"
        )
    profile = _publish_profile(payload)
    applicant = str(payload.get("user_name") or operator).strip()
    repo = get_product_repository()

    market_payload = {
        "target_type": target_type,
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
        # 未审核的新配置不会继续对外展示）；精选标记由业务人员维护，重新发布不清除。
        old_payload = dict(records[0].get("payload") or {})
        for key in ("featured", "featured_by"):
            if key in old_payload:
                market_payload[key] = old_payload[key]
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
        "target_type": target_type,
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


async def _validate_publish_prompt(agent_code: str, repo: Any) -> None:
    """发布审批前复检系统提示词；未绑定模板的历史智能体放行。"""
    template_id = await get_agent_prompt_template_id(
        agent_code, repository=repo
    )
    if not template_id:
        return
    try:
        agent = await _service().get_agent(agent_code)
        template = await get_prompt_template(template_id, repository=repo)
        validate_and_compose(template, agent.get("system_prompt"))
    except PromptTemplateError as exc:
        raise HTTPException(status_code=422, detail=exc.as_detail()) from exc
    except (ManageClientError, AgentServiceError) as exc:
        raise HTTPException(
            status_code=502, detail=f"发布前校验系统提示词失败：{exc}"
        ) from exc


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
    target_type = (
        "orchestration"
        if str(review_payload.get("target_type") or "") == "orchestration"
        else "agent"
    )
    publish_concurrency: dict[str, int] | None = None
    published_version_no = ""
    if review_type == REVIEW_TYPE_PUBLISH and decision == STATUS_APPROVED:
        from ..adapters.bocomagent.concurrency import concurrency_config

        try:
            publish_concurrency = concurrency_config.validate_target_concurrency(
                review_payload.get("concurrency")
            )
            preview = await concurrency_config.preview_concurrency(
                agent_code, publish_concurrency, target_type=target_type
            )
            await concurrency_config.check_container_budget(
                target_type, agent_code, preview["containers"]
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if target_type == "agent":
            await _validate_publish_prompt(agent_code, repo)
            try:
                version = await _version_service().publish_approved(
                    agent_code,
                    scene_code=await resolve_agent_scene_code(
                        agent_code, repository=repo
                    ),
                )
                published_version_no = str(version["version_no"])
            except Exception as exc:  # noqa: BLE001 - 版本落库失败则整次审批不通过
                raise HTTPException(
                    status_code=502, detail=f"发布审核记录版本失败：{exc}"
                ) from exc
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
                    "target_type": target_type,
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
        if decision == STATUS_APPROVED:
            await apply_publish_concurrency(
                agent_code,
                publish_concurrency,
                reviewer,
                target_type=target_type,
                repository=repo,
            )
    elif decision == STATUS_APPROVED:
        # 删除审批通过才真删：先删 SDK 智能体，再清市场与审批等平台记录
        await _ensure_not_in_orchestration(agent_code)
        try:
            await _service().delete_agent(agent_code)
        except ManageClientError as exc:
            if exc.status_code != 404:
                raise HTTPException(status_code=502, detail=exc.detail) from exc
        except AgentServiceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await purge_agent_records(agent_code)
    result: dict[str, Any] = {"success": True, "status": decision}
    if published_version_no:
        result["version_no"] = published_version_no
    return result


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
    merged = dict(records[0].get("payload") or {})
    merged.update(payload)
    updated = await repo.update(
        MARKET, records[0]["id"], {"payload": merged}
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


@router.post("/agent/market/{agent_code}/feature")
async def feature_agent(agent_code: str, request: Request) -> dict[str, Any]:
    """上架精品（curator）：前置条件为智能体已在市场 published。"""
    operator = await require_curator(request)
    repo = get_product_repository()
    records = await repo.list(
        MARKET, filters={"agent_code": agent_code, "status": MARKET_PUBLISHED}
    )
    if not records:
        raise HTTPException(
            status_code=409, detail="仅已发布智能体可上架精品"
        )
    record = records[0]
    payload = dict(record.get("payload") or {})
    payload.update({"featured": True, "featured_by": operator})
    updated = await repo.update(MARKET, record["id"], {"payload": payload})
    return _view(updated or record)


@router.delete("/agent/market/{agent_code}/feature")
async def unfeature_agent(agent_code: str, request: Request) -> dict[str, Any]:
    """下架精品（curator）：从平台精品移除，不影响市场发布状态。"""
    await require_curator(request)
    repo = get_product_repository()
    records = await repo.list(
        MARKET, filters={"agent_code": agent_code, "status": MARKET_PUBLISHED}
    )
    if not records:
        raise HTTPException(status_code=404, detail="market agent not found")
    record = records[0]
    payload = dict(record.get("payload") or {})
    payload["featured"] = False
    payload.pop("featured_by", None)
    updated = await repo.update(MARKET, record["id"], {"payload": payload})
    return _view(updated or record)


# ── 模板 ────────────────────────────────────────────────────────

TEMPLATE_TYPE_AGENT = "agent"
TEMPLATE_TYPE_ORCHESTRATION = "orchestration"
TEMPLATE_TYPES = (TEMPLATE_TYPE_AGENT, TEMPLATE_TYPE_ORCHESTRATION)
_TEMPLATE_METADATA_FIELDS = (
    "name",
    "description",
    "category",
    "enabled",
    "sort_order",
)
_MEMBER_SNAPSHOT_FIELDS = (
    "name",
    "agent_type",
    "description",
    "system_prompt",
    "prompt_template_id",
    "model_name",
    "local_tools",
    "config_json",
    "hitl",
    "status",
    "version",
    "is_default",
    "sort_order",
)


def _template_metadata(
    payload: dict[str, Any],
    *,
    fallback_name: str,
    fallback_description: str,
) -> dict[str, Any]:
    name = str(payload.get("name") or payload.get("title") or "").strip()
    if not name:
        name = fallback_name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="模板名称不能为空")
    description = str(
        payload.get("description") or fallback_description or ""
    ).strip()
    try:
        sort_order = int(payload.get("sort_order") or 0)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="sort_order 必须为整数") from exc
    return {
        "name": name,
        "description": description,
        "category": str(payload.get("category") or "").strip(),
        "enabled": bool(payload.get("enabled", True)),
        "sort_order": sort_order,
    }


async def _find_duplicate_template(
    repo: Any,
    *,
    template_type: str,
    field: str,
    value: str,
    existing_id: str | None,
) -> None:
    for row in await repo.list(TEMPLATES):
        if row["id"] == existing_id:
            continue
        data = row.get("payload") or {}
        if data.get("template_type") != template_type:
            continue
        if str(data.get(field) or "") == value:
            raise HTTPException(
                status_code=409, detail="该来源已收录为同类型模板"
            )


async def _normalize_template(
    repo: Any,
    service: AgentService,
    orch_service: OrchestrationService,
    payload: dict[str, Any],
    *,
    existing_id: str | None = None,
) -> dict[str, Any]:
    """校验并构造模板记录：单智能体模板或编排模板。"""
    ttype = str(payload.get("template_type") or TEMPLATE_TYPE_AGENT).strip()
    if ttype not in TEMPLATE_TYPES:
        raise HTTPException(
            status_code=422,
            detail="模板类型仅支持 agent / orchestration",
        )

    if ttype == TEMPLATE_TYPE_AGENT:
        try:
            source = normalize_agent_code(payload.get("source_agent_code"))
        except InvalidAgentCodeError as exc:
            raise HTTPException(status_code=422, detail=f"来源智能体非法：{exc}") from exc
        agent = await _load_agent(source, service)
        try:
            refs = await orch_service.find_agent_references(source)
        except (OrchestrationError, ManageClientError, AgentServiceError) as exc:
            raise _orchestration_http_error(exc) from exc
        if refs:
            raise HTTPException(
                status_code=422,
                detail="该智能体是编排参与方，请使用编排模板收录",
            )
        await _find_duplicate_template(
            repo,
            template_type=ttype,
            field="source_agent_code",
            value=source,
            existing_id=existing_id,
        )
        meta = _template_metadata(
            payload,
            fallback_name=str(agent.get("name") or source),
            fallback_description=str(agent.get("description") or ""),
        )
        return {
            **meta,
            "template_type": ttype,
            "source_agent_code": source,
            "agent_codes": [source],
        }

    intent_type = str(payload.get("intent_type") or "").strip()
    if not intent_type:
        raise HTTPException(status_code=422, detail="请选择要收录的编排")
    try:
        view = await orch_service.get_orchestration(intent_type)
    except (OrchestrationError, ManageClientError, AgentServiceError) as exc:
        raise _orchestration_http_error(exc) from exc
    if view["pattern_type"] not in EXECUTABLE_PATTERNS:
        raise HTTPException(
            status_code=422,
            detail="该编排模式依赖预装配实例，不支持模板化",
        )
    await _find_duplicate_template(
        repo,
        template_type=ttype,
        field="intent_type",
        value=intent_type,
        existing_id=existing_id,
    )
    member_codes: list[str] = []
    if view.get("agent"):
        member_codes.append(str(view["agent"]))
    for code in view.get("sub_agent_names") or []:
        if code not in member_codes:
            member_codes.append(str(code))
    members: list[dict[str, Any]] = []
    for code in member_codes:
        agent = await _load_agent(code, service)
        profile = {
            key: agent[key]
            for key in _MEMBER_SNAPSHOT_FIELDS
            if key in agent
        }
        profile["name"] = str(agent.get("name") or code)
        members.append({"source_agent_code": code, "profile": profile})
    meta = _template_metadata(
        payload,
        fallback_name=str(view.get("name") or intent_type),
        fallback_description=str(view.get("description") or ""),
    )
    return {
        **meta,
        "template_type": ttype,
        "intent_type": intent_type,
        "intent": {
            "intent_name": str(view.get("name") or intent_type),
            "category": str(view.get("category") or ""),
            "description": str(view.get("description") or ""),
            "typical_questions": list(view.get("typical_questions") or []),
            "pattern_type": view["pattern_type"],
            "sub_agent_names": list(view.get("sub_agent_names") or []),
            "max_rounds": view.get("max_rounds"),
            "status": view.get("status", 1),
            "sort_order": view.get("sort_order", 0),
        },
        "mapping_agent": view.get("agent") or None,
        "members": members,
    }


def _template_agent_summary(
    agent_code: str, view: dict[str, Any]
) -> dict[str, Any]:
    return {
        **view,
        "agent_code": agent_code,
        "name": str(view.get("name") or agent_code),
        "description": str(view.get("description") or ""),
    }


async def _copy_template_agent(
    service: AgentService, source_code: str, *, operator: str
) -> tuple[str, dict[str, Any]]:
    source = await _load_agent(source_code, service)
    base_name = str(source.get("name") or source_code)
    new_name = f"{base_name}-副本"
    overrides = {"name": new_name, "scene_code": ""}
    initial = generated_agent_code(new_name, UNSCOPED_SCENE)
    candidate = initial
    for attempt in range(4):
        if attempt > 0:
            candidate = f"{UNSCOPED_SCENE}_{secrets.token_hex(4)}"
        try:
            result = await service.copy_agent(
                source_code, candidate, overrides, operator=operator
            )
        except ManageClientError as exc:
            if exc.status_code == 409 and attempt < 3:
                continue
            if exc.status_code == 404:
                raise HTTPException(
                    status_code=404, detail=f"智能体不存在：{source_code}"
                ) from exc
            raise HTTPException(status_code=502, detail=exc.detail) from exc
        except AgentServiceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PromptTemplateError as exc:
            raise HTTPException(status_code=422, detail=exc.as_detail()) from exc
        return candidate, result
    raise HTTPException(
        status_code=409, detail=f"agent_code 生成冲突：{initial}"
    )


async def _create_agent_from_snapshot(
    service: AgentService,
    profile: dict[str, Any],
    *,
    operator: str,
) -> tuple[str, dict[str, Any]]:
    payload = {
        key: profile[key]
        for key in _MEMBER_SNAPSHOT_FIELDS
        if key in profile
    }
    base_name = str(payload.get("name") or "智能体")
    new_name = f"{base_name}-副本"
    payload["name"] = new_name
    payload["description"] = str(payload.get("description") or "")
    payload.setdefault("agent_type", "NORMAL")
    payload["scene_code"] = ""
    initial = generated_agent_code(new_name, UNSCOPED_SCENE)
    candidate = initial
    for attempt in range(4):
        if attempt > 0:
            candidate = f"{UNSCOPED_SCENE}_{secrets.token_hex(4)}"
        try:
            result = await service.create_agent(
                candidate, payload, operator=operator
            )
        except ManageClientError as exc:
            if exc.status_code == 409 and attempt < 3:
                continue
            raise HTTPException(status_code=502, detail=exc.detail) from exc
        except AgentServiceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PromptTemplateError as exc:
            raise HTTPException(status_code=422, detail=exc.as_detail()) from exc
        return candidate, result
    raise HTTPException(
        status_code=409, detail=f"agent_code 生成冲突：{initial}"
    )


async def _rollback_template_use(
    service: AgentService,
    orch_service: OrchestrationService,
    agent_codes: list[str],
    intent_type: str | None,
) -> None:
    if intent_type:
        try:
            await orch_service.delete_orchestration(intent_type)
        except Exception:  # noqa: BLE001 - 回滚尽力而为
            pass
    for code in reversed(agent_codes):
        try:
            await service.delete_agent(code)
        except Exception:  # noqa: BLE001 - 回滚尽力而为
            pass


@router.get("/agent/template")
async def list_templates(
    pageNum: int = 1, pageSize: int = 20, category: str | None = None
) -> dict[str, Any]:
    records = await get_product_repository().list(TEMPLATES)
    if category:
        records = [
            r for r in records
            if (r.get("payload") or {}).get("category") == category
        ]
    start = (pageNum - 1) * pageSize
    items = [_view(r) for r in records[start:start + pageSize]]
    return {"items": items, "templates": items, "total": len(records)}


@router.get("/agent/template/agents")
async def list_template_agents(
    pageNum: int = 1,
    pageSize: int = 10,
    category: str | None = None,
) -> dict[str, Any]:
    """模板页卡片数据：单智能体联查 SDK，编排模板读取快照元数据。"""
    repo = get_product_repository()
    records = await repo.list(TEMPLATES)
    service = _service()
    entries: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for record in records:
        payload = dict(record.get("payload") or {})
        if payload.get("enabled") is False:
            continue
        if category and payload.get("category") != category:
            continue
        entries.append((record, payload))
    entries.sort(
        key=lambda pair: str(pair[0].get("updated_at") or pair[0].get("created_at") or ""),
        reverse=True,
    )
    entries.sort(key=lambda pair: int(pair[1].get("sort_order") or 0))
    total = len(entries)
    page = max(pageNum, 1)
    size = max(pageSize, 1)
    start = (page - 1) * size
    agents: list[dict[str, Any]] = []
    for record, payload in entries[start:start + size]:
        ttype = str(payload.get("template_type") or TEMPLATE_TYPE_AGENT)
        if ttype == TEMPLATE_TYPE_ORCHESTRATION:
            intent = payload.get("intent") or {}
            members = payload.get("members") or []
            codes = [
                str(item.get("source_agent_code") or "")
                for item in members
                if item.get("source_agent_code")
            ]
            name = str(
                payload.get("name")
                or intent.get("intent_name")
                or payload.get("intent_type")
                or ""
            )
            description = str(
                payload.get("description") or intent.get("description") or ""
            )
            agents.append({
                "id": record["id"],
                "template_id": record["id"],
                "template_type": ttype,
                "intent_type": payload.get("intent_type", ""),
                "pattern_type": intent.get("pattern_type", ""),
                "agent_codes": codes,
                "member_count": len(codes),
                "name": name,
                "description": description,
                "category": payload.get("category", ""),
                "enabled": payload.get("enabled", True),
                "data": {
                    "name": name,
                    "description": description,
                    "pattern_type": intent.get("pattern_type", ""),
                },
                "created_at": record.get("created_at"),
                "updated_at": record.get("updated_at"),
            })
            continue
        source_code = str(payload.get("source_agent_code") or "")
        try:
            agent = await service.get_agent(source_code) if source_code else {}
        except (ManageClientError, AgentServiceError):
            agent = {}
        name = str(payload.get("name") or agent.get("name") or source_code)
        description = str(payload.get("description") or agent.get("description") or "")
        agents.append({
            "id": record["id"],
            "template_id": record["id"],
            "agent_code": source_code,
            "source_agent_code": source_code,
            "agent_codes": [source_code] if source_code else [],
            "template_type": ttype,
            "name": name,
            "description": description,
            "category": payload.get("category", ""),
            "enabled": payload.get("enabled", True),
            "data": {"name": name, "description": description},
            "created_at": record.get("created_at"),
            "updated_at": record.get("updated_at"),
        })
    return {"agents": agents, "total": total}


@router.get("/agent/template/categories")
async def list_categories() -> dict[str, Any]:
    records = await get_product_repository().list(TEMPLATES)
    categories = sorted({
        str((record.get("payload") or {}).get("category") or "").strip()
        for record in records
    } - {""})
    return {
        "categories": categories,
        "items": [
            {"slug": c, "name": c, "displayName": c} for c in categories
        ],
        "total": len(categories),
    }


@router.get("/agent/template/{template_id}")
async def get_template(template_id: str) -> dict[str, Any]:
    record = await get_product_repository().get(TEMPLATES, template_id)
    if record is None:
        raise HTTPException(status_code=404, detail="template not found")
    return _view(record)


@router.post("/agent/template", status_code=201)
async def create_template(
    payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    """收录模板（仅 reviewer）：单智能体模板或编排模板。"""
    operator = await require_reviewer(request)
    repo = get_product_repository()
    normalized = await _normalize_template(
        repo, _service(), _orchestration_service(), payload
    )
    record = {
        "id": new_id(),
        "user_id": operator,
        "payload": normalized,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await repo.insert(TEMPLATES, record)
    return _view(record)


@router.put("/agent/template/{template_id}")
async def update_template(
    template_id: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    await require_reviewer(request)
    repo = get_product_repository()
    record = await repo.get(TEMPLATES, template_id)
    if record is None:
        raise HTTPException(status_code=404, detail="template not found")
    if any(
        key in payload
        for key in ("template_type", "source_agent_code", "intent_type", "agent_codes")
    ):
        raise HTTPException(
            status_code=422, detail="不支持修改模板类型或来源"
        )
    merged = dict(record.get("payload") or {})
    for key in _TEMPLATE_METADATA_FIELDS:
        if key in payload:
            merged[key] = payload[key]
    if "name" in payload:
        merged["name"] = str(payload.get("name") or "").strip()
        if not merged["name"]:
            raise HTTPException(status_code=422, detail="模板名称不能为空")
    if "sort_order" in payload:
        try:
            merged["sort_order"] = int(payload.get("sort_order") or 0)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="sort_order 必须为整数") from exc
    if "enabled" in payload:
        merged["enabled"] = bool(payload["enabled"])
    updated = await repo.update(TEMPLATES, template_id, {"payload": merged})
    return _view(updated or record)


@router.delete("/agent/template/{template_id}", status_code=204)
async def delete_template(template_id: str, request: Request) -> None:
    await require_reviewer(request)
    if not await get_product_repository().delete(TEMPLATES, template_id):
        raise HTTPException(status_code=404, detail="template not found")


@router.post("/agent/template/{template_id}/use")
async def use_template(
    template_id: str, request: Request
) -> dict[str, Any]:
    """使用模板：复制到当前用户的无归属开发空间。

    单智能体模板复制其基础配置；编排模板为快照中的成员生成新
    ``agent_code``，并重建意图与 sub_agent_names 映射。技能关联、工具
    关联与凭证不随模板复制。
    """
    operator = current_user(request)
    repo = get_product_repository()
    record = await repo.get(TEMPLATES, template_id)
    if record is None:
        raise HTTPException(status_code=404, detail="模板不存在")
    payload = dict(record.get("payload") or {})
    if payload.get("enabled") is False:
        raise HTTPException(status_code=404, detail="模板已下架")
    ttype = str(payload.get("template_type") or TEMPLATE_TYPE_AGENT)
    service = _service()
    if ttype == TEMPLATE_TYPE_AGENT:
        source_code = str(payload.get("source_agent_code") or "").strip()
        if not source_code:
            raise HTTPException(status_code=422, detail="模板缺少来源智能体")
        new_code, view = await _copy_template_agent(
            service, source_code, operator=operator
        )
        copied = [_template_agent_summary(new_code, view)]
        primary = copied[0]
        primary_data = {
            "name": primary["name"],
            "description": primary["description"],
        }
        for key in (
            "system_prompt", "model_name", "agent_type", "scene_code",
            "local_tools", "config_json", "hitl",
        ):
            if key in primary:
                primary_data[key] = primary[key]
        return {
            "success": True,
            "id": new_code,
            "agent_code": new_code,
            "template_type": ttype,
            "data": primary_data,
            "agents": copied,
            "agent_codes": [new_code],
        }

    if ttype != TEMPLATE_TYPE_ORCHESTRATION:
        raise HTTPException(status_code=422, detail="模板类型非法")
    members = payload.get("members") or []
    intent = payload.get("intent") or {}
    if not members or not intent:
        raise HTTPException(status_code=422, detail="编排模板快照不完整")
    source_sub_agents = list(intent.get("sub_agent_names") or [])
    orch_service = _orchestration_service()
    mapping: dict[str, str] = {}
    copied_agents: list[dict[str, Any]] = []
    created_codes: list[str] = []
    created_intent: str | None = None
    try:
        for member in members:
            source_code = str(member.get("source_agent_code") or "")
            profile = dict(member.get("profile") or {})
            if not source_code or not profile:
                raise HTTPException(status_code=422, detail="编排模板成员快照不完整")
            new_code, view = await _create_agent_from_snapshot(
                service, profile, operator=operator
            )
            mapping[source_code] = new_code
            created_codes.append(new_code)
            copied_agents.append(_template_agent_summary(new_code, view))
        new_sub_agents = [mapping[code] for code in source_sub_agents]
        mapping_source = str(payload.get("mapping_agent") or "").strip()
        new_main = mapping.get(mapping_source) if mapping_source else None
        if mapping_source and not new_main:
            raise HTTPException(status_code=422, detail="编排模板主智能体快照缺失")
        if not new_main and new_sub_agents:
            new_main = new_sub_agents[0]
        original_name = str(intent.get("intent_name") or "编排")
        created = await orch_service.create_orchestration(
            {
                "name": f"{original_name}-副本",
                "category": intent.get("category", ""),
                "description": intent.get("description", ""),
                "scene_code": "",
                "typical_questions": intent.get("typical_questions", []),
                "pattern_type": intent.get("pattern_type"),
                "sub_agent_names": new_sub_agents,
                "max_rounds": intent.get("max_rounds"),
                "agent": new_main,
                "status": intent.get("status", 1),
                "sort_order": intent.get("sort_order", 0),
            },
            operator=operator,
        )
        created_intent = created["intent_type"]
    except HTTPException:
        await _rollback_template_use(
            service, orch_service, created_codes, created_intent
        )
        raise
    except (
        OrchestrationError,
        ManageClientError,
        AgentServiceError,
        PromptTemplateError,
    ) as exc:
        await _rollback_template_use(
            service, orch_service, created_codes, created_intent
        )
        raise _orchestration_http_error(exc) from exc
    return {
        "success": True,
        "id": created["intent_type"],
        "intent_type": created["intent_type"],
        "template_type": TEMPLATE_TYPE_ORCHESTRATION,
        "orchestration": created,
        "data": {
            "name": created["name"],
            "description": created["description"],
            "pattern_type": created["pattern_type"],
        },
        "agents": copied_agents,
        "agent_codes": created_codes,
    }
