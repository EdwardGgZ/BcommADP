"""跨服务智能体配置迁移门面（测试导出 → 生产导入）。

SDK 原生配置包（agent_config + skills/tools）由 SDK manage API 产生并原样透传；
平台侧附加「发布档案 + 并发配置」形成增强包。导入时 SDK 部分原样交回 SDK，
平台部分落为待发布草稿态（market reviewing + publish review pending），
导入不等于上架——须经审核员在审核页批准后才 published 并生效并发。

不改 SDK whl：仅调用 manage_client.export_agents / import_agents。
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException, Request

from ..ids import is_builtin_agent
from ..sdk.manage_client import ManageClientError
from . import identity, market, ownership
from .ownership import OwnershipError
from .prompt_templates import (
    DEFAULT_TEMPLATE_ID,
    PromptTemplateError,
    bind_agent_prompt_template,
    get_agent_prompt_template_id,
    get_prompt_template,
    validate_and_compose,
)
from .store import get_product_repository, new_id, now_iso

logger = logging.getLogger("bocomadp.transfer")

router = identity.platform_router(
    prefix="/api/agent", tags=["platform-transfer"]
)

PACKAGE_FORMAT = "bocomadp-agent-package"
PACKAGE_VERSION = 1
PLATFORM_KEY = "platform"

# 发布档案字段（与 market._publish_profile 一致）
_PROFILE_FIELDS = (
    "department",
    "system_name",
    "tag",
    "publish_description",
)


class TransferError(ValueError):
    """整包拒绝：格式或平台段非法。"""


def _manage_client():
    from ..sdk.manage_client import ManageClient

    return ManageClient()


def _validate_package(package: Any) -> dict[str, Any]:
    if not isinstance(package, dict):
        raise TransferError("配置包必须是对象")
    if package.get("format") not in (None, PACKAGE_FORMAT):
        raise TransferError(f"不支持的配置包格式：{package.get('format')}")
    try:
        version = int(package.get("version") or 0)
    except (TypeError, ValueError) as exc:
        raise TransferError(
            f"不支持的配置包版本：{package.get('version')}"
        ) from exc
    if version != PACKAGE_VERSION:
        raise TransferError(f"不支持的配置包版本：{package.get('version')}")
    agents = package.get("agents")
    if not isinstance(agents, list) or not agents:
        raise TransferError("配置包缺少 agents")
    _validate_platform_segment(package.get(PLATFORM_KEY))
    return package


def _validate_platform_segment(segment: Any) -> None:
    """整包校验平台段：字段非法时一条 SDK 配置都不落库。"""
    from ..adapters.bocomagent.concurrency import concurrency_config

    if segment is None:
        return
    if not isinstance(segment, dict):
        raise TransferError("配置包 platform 段必须是对象")
    for code, info in segment.items():
        if not isinstance(info, dict):
            raise TransferError(f"配置包 platform.{code} 必须是对象")
        if info.get("profile") is not None and not isinstance(info["profile"], dict):
            raise TransferError(f"配置包 platform.{code}.profile 必须是对象")
        try:
            concurrency_config.validate_target_concurrency(info.get("concurrency"))
        except ValueError as exc:
            raise TransferError(
                f"配置包 platform.{code}.concurrency 非法：{exc}"
            ) from exc


async def _platform_segment(agent_codes: list[str]) -> dict[str, dict[str, Any]]:
    """从平台真源读取每个目标的发布档案与并发配置，组装平台段。"""
    from ..adapters.bocomagent.concurrency import concurrency_config

    repo = get_product_repository()
    segment: dict[str, dict[str, Any]] = {}
    for code in agent_codes:
        markets = await repo.list(
            market.MARKET, filters={"agent_code": code}
        )
        profile: dict[str, Any] = {}
        if markets:
            src = dict(markets[0].get("payload") or {})
            profile = {key: src.get(key, "") for key in _PROFILE_FIELDS}
        concurrency = await concurrency_config.get_concurrency(code)
        template_id = await get_agent_prompt_template_id(
            code, repository=repo
        )
        segment[code] = {
            "profile": profile,
            "concurrency": {
                "containers": concurrency.get(
                    "containers", concurrency_config.default_scene_containers()
                ),
            },
            "prompt_template_id": template_id or DEFAULT_TEMPLATE_ID,
        }
    return segment


async def export_config(agent_codes: list[str], *, operator: str) -> dict[str, Any]:
    """导出平台增强包：SDK 配置 + 平台发布档案/并发配置。"""
    codes = [str(code or "").strip() for code in agent_codes if str(code or "").strip()]
    if not codes:
        raise TransferError("agent_codes 不能为空")
    sdk_package = await _manage_client().export_agents(codes, operator=operator)
    if not isinstance(sdk_package, dict):
        raise TransferError("SDK 导出包格式异常")
    platform_segment = await _platform_segment(codes)
    return {
        "format": PACKAGE_FORMAT,
        "version": PACKAGE_VERSION,
        **sdk_package,
        PLATFORM_KEY: platform_segment,
    }


async def _compose_import_prompts(
    sdk_package: dict[str, Any], segment: dict[str, Any]
) -> list[tuple[str, str]]:
    """导入前逐条校验提示词并拼接输入边界，返回待写入的模板绑定。"""
    repo = get_product_repository()
    bindings: list[tuple[str, str]] = []
    agents = sdk_package.get("agents") or []
    for item in agents:
        if not isinstance(item, dict):
            continue
        code = str(
            item.get("agent_code") or item.get("agentCode") or ""
        ).strip()
        info = segment.get(code) if isinstance(segment, dict) else None
        template_id = str(
            (info or {}).get("prompt_template_id") or ""
        ).strip() or DEFAULT_TEMPLATE_ID
        prompt = item.get("system_prompt")
        if prompt is None and isinstance(item.get("config"), dict):
            prompt = item["config"].get("system_prompt")
        if code and is_builtin_agent(code):
            continue
        try:
            template = await get_prompt_template(template_id, repository=repo)
            composed = validate_and_compose(template, prompt)
        except PromptTemplateError as exc:
            label = code or "(未命名)"
            raise TransferError(
                f"配置包中智能体 {label} 的系统提示词校验失败：{exc.message}"
            ) from exc
        item["system_prompt"] = composed
        if code:
            bindings.append((code, template_id))
    return bindings


async def import_config(package: Any, *, operator: str) -> dict[str, Any]:
    """导入配置包：SDK 部分落库，平台部分落待发布草稿态，不自动上架。"""
    data = _validate_package(package)
    sdk_package = {
        key: value
        for key, value in data.items()
        if key not in ("format", "version", PLATFORM_KEY)
    }
    from .tool_names import normalize_tool_name

    for item in sdk_package.get("agents") or []:
        if isinstance(item, dict) and isinstance(item.get("local_tools"), list):
            item["local_tools"] = [
                normalize_tool_name(name) for name in item["local_tools"]
            ]
    segment = data.get(PLATFORM_KEY) or {}
    bindings = await _compose_import_prompts(sdk_package, segment)

    import_result = await _manage_client().import_agents(
        sdk_package, operator=operator
    )
    succeeded = _succeeded_codes(import_result)
    repo = get_product_repository()
    for code, template_id in bindings:
        if code in succeeded:
            await bind_agent_prompt_template(
                code,
                template_id,
                user_id=operator,
                repository=repo,
            )
    drafted = await _draft_platform_targets(segment, import_result, operator=operator)
    return {
        **import_result,
        "platform_drafted": drafted,
    }


async def _draft_platform_targets(
    segment: dict[str, Any], import_result: Any, operator: str
) -> list[str]:
    """为导入成功的智能体写待发布草稿态（market reviewing + review pending）。

    SDK 逐条结果里仅 created/updated 视为成功落库；failed/skipped 不写平台态。
    """
    succeeded = _succeeded_codes(import_result)
    repo = get_product_repository()
    drafted: list[str] = []
    for code, info in segment.items():
        if code not in succeeded:
            continue
        if not isinstance(info, dict):
            continue
        profile = dict(info.get("profile") or {})
        market_payload = {
            "name": profile.get("name") or code,
            "description": profile.get("description", ""),
            "applicant": operator,
            "department": profile.get("department", ""),
            "system_name": profile.get("system_name", ""),
            "tag": profile.get("tag", ""),
            "tags": [profile["tag"]] if profile.get("tag") else [],
            "publish_description": profile.get("publish_description", ""),
            "user_id": operator,
            "featured": False,
        }
        await _upsert_reviewing_market(code, market_payload, operator)
        await _upsert_pending_review(
            code, market_payload, operator,
            concurrency=info.get("concurrency") or {},
        )
        drafted.append(code)
    return drafted


def _succeeded_codes(import_result: Any) -> set[str]:
    """从 SDK 导入结果中提取 created/updated 的 agent_code。"""
    codes: set[str] = set()
    if not isinstance(import_result, dict):
        return codes
    for item in import_result.get("results") or []:
        if not isinstance(item, dict):
            continue
        if item.get("action") in ("created", "updated"):
            code = str(item.get("agent_code") or "").strip()
            if code:
                codes.add(code)
    return codes


async def _upsert_reviewing_market(
    code: str, payload: dict[str, Any], operator: str
) -> None:
    repo = get_product_repository()
    records = await repo.list(market.MARKET, filters={"agent_code": code})
    if records:
        await repo.update(
            market.MARKET,
            records[0]["id"],
            {"status": market.MARKET_REVIEWING, "payload": payload},
        )
    else:
        await repo.insert(
            market.MARKET,
            {
                "id": new_id(),
                "user_id": operator,
                "agent_code": code,
                "status": market.MARKET_REVIEWING,
                "payload": payload,
                "created_at": now_iso(),
                "updated_at": now_iso(),
            },
        )


async def _upsert_pending_review(
    code: str,
    payload: dict[str, Any],
    operator: str,
    *,
    concurrency: dict[str, Any],
) -> None:
    repo = get_product_repository()
    records = await repo.list(
        market.REVIEWS,
        filters={"agent_code": code, "review_type": market.REVIEW_TYPE_PUBLISH},
    )
    review_payload = {
        "applicant": payload.get("applicant", operator),
        "name": payload.get("name", code),
        "description": payload.get("description", ""),
        "department": payload.get("department", ""),
        "system_name": payload.get("system_name", ""),
        "tag": payload.get("tag", ""),
        "publish_description": payload.get("publish_description", ""),
        "concurrency": concurrency,
    }
    if records:
        await repo.update(
            market.REVIEWS,
            records[0]["id"],
            {"status": market.STATUS_PENDING, "payload": review_payload},
        )
    else:
        await repo.insert(
            market.REVIEWS,
            {
                "id": new_id(),
                "user_id": operator,
                "agent_code": code,
                "review_type": market.REVIEW_TYPE_PUBLISH,
                "status": market.STATUS_PENDING,
                "payload": review_payload,
                "created_at": now_iso(),
                "updated_at": now_iso(),
            },
        )


# ── 平台路由 ────────────────────────────────────────────────

def _manage_error(exc: ManageClientError) -> HTTPException:
    status = exc.status_code if exc.status_code < 500 else 502
    return HTTPException(status_code=status, detail=exc.detail)


@router.post("/config/export")
async def export_agent_config(
    payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    """导出增强配置包：owner 可导出本人智能体，审核员/管理员可导出任意。"""
    from ..services.agent_service import AgentService

    operator = identity.current_user(request)
    codes = [
        str(code or "").strip()
        for code in (payload or {}).get("agentCodes") or []
        if str(code or "").strip()
    ]
    if not codes:
        raise HTTPException(status_code=422, detail="agentCodes 不能为空")
    service = AgentService(_manage_client())
    for code in codes:
        try:
            await ownership.require_agent_owner(service, code, operator)
        except OwnershipError as exc:
            raise HTTPException(
                status_code=exc.status_code, detail=str(exc)
            ) from exc
        except ManageClientError as exc:
            raise _manage_error(exc) from exc
    try:
        return await export_config(codes, operator=operator)
    except TransferError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ManageClientError as exc:
        raise _manage_error(exc) from exc


@router.post("/config/import")
async def import_agent_config(
    payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    """导入增强配置包：仅 reviewer/admin 可用，落草稿态而非直接上架。"""
    operator = await identity.require_reviewer(request)
    try:
        return await import_config(payload, operator=operator)
    except TransferError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ManageClientError as exc:
        raise _manage_error(exc) from exc
