"""平台预警告警管理路由（第一版：规则管理 + 历史告警）。

读接口与写接口均要求运维权限（``require_operator`` = 审核员/管理员），
与并发配置接口同一口径；普通用户不暴露预警数据。

响应统一 ``{code, message, data}``（``code=0`` 成功）；错误语义：

- 401 未认证（平台路由统一依赖）；
- 403 无运维权限；
- 404 规则不存在；
- 409 规则已存在 / 规则版本冲突；
- 422 字段级校验失败（未知指标、越界阈值、改身份字段、非法统计窗口等）。
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Query, Request

from ..alerting import metrics as metrics_mod
from ..alerting import rules as rules_mod
from ..alerting import settings as settings_mod
from ..alerting import store as store_mod
from ..alerting.evaluator import get_evaluator
from ..api import envelope
from ..products.identity import platform_router, require_operator

router = platform_router(prefix="/api/alerts", tags=["platform-alerts"])


def _rule_error(exc: Exception) -> HTTPException:
    if isinstance(exc, rules_mod.RuleNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (rules_mod.VersionConflict, rules_mod.RuleExists)):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, rules_mod.RuleError):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


def _expected_version(
    body: dict[str, Any] | None, query_value: int | None
) -> int | None:
    if query_value is not None:
        return query_value
    if isinstance(body, dict) and body.get("expected_version") is not None:
        try:
            return int(body["expected_version"])
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=422, detail="expected_version 必须是整数"
            ) from exc
    return None


def _rule_payload(payload: Any) -> Any:
    """剥掉控制字段 ``expected_version``，只把规则字段交给规则模型校验。"""
    if isinstance(payload, dict):
        body = dict(payload)
        body.pop("expected_version", None)
        return body
    return payload


# ── 历史告警 ─────────────────────────────────────────────────────

@router.get("/history")
async def list_alert_history(
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    status: str = Query(default=""),
    metric: str = Query(default=""),
    scope: str = Query(default=""),
    rule_id: str = Query(default=""),
    severity: str = Query(default=""),
    fingerprint: str = Query(default=""),
    agent_code: str = Query(default=""),
    agent_name: str = Query(default=""),
) -> dict[str, Any]:
    await require_operator(request)
    data = await store_mod.list_history(
        limit=limit,
        offset=offset,
        status=status,
        metric=metric,
        scope=scope,
        rule_id=rule_id,
        severity=severity,
        fingerprint=fingerprint,
        agent_code=agent_code,
        agent_name=agent_name,
    )
    return envelope(data)


# ── 运行期统计窗口配置 ────────────────────────────────────────────

@router.get("/config")
async def get_alert_config(request: Request) -> dict[str, Any]:
    await require_operator(request)
    return envelope(
        {"window_minutes": await settings_mod.load_window_minutes()}
    )


@router.post("/config")
async def update_alert_config(
    payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    await require_operator(request)
    if not isinstance(payload, dict) or "window_minutes" not in payload:
        raise HTTPException(status_code=422, detail="必须提供 window_minutes")
    try:
        saved = await settings_mod.save_window_minutes(
            payload.get("window_minutes")
        )
    except settings_mod.SettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return envelope({"window_minutes": saved})


# ── 规则管理 ─────────────────────────────────────────────────────

@router.get("/rules")
async def list_rules(request: Request) -> dict[str, Any]:
    await require_operator(request)
    versioned = await rules_mod.load_rules_versioned()
    return envelope(
        {
            "version": versioned["version"],
            "source": versioned.get("source", "store"),
            "rules": versioned["rules"],
            "available_metrics": metrics_mod.METRIC_CATALOG,
        }
    )


@router.post("/rules", status_code=201)
async def create_rule(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    await require_operator(request)
    try:
        saved = await rules_mod.create_rule(
            _rule_payload(payload),
            expected_version=_expected_version(payload, None),
        )
    except Exception as exc:  # noqa: BLE001 - 统一映射为 HTTP 语义
        raise _rule_error(exc) from exc
    return envelope(saved)


@router.put("/rules")
async def replace_rules(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    """整份覆盖；必须带 ``expected_version``，避免互相抹掉。"""
    await require_operator(request)
    expected = _expected_version(payload, None)
    if expected is None:
        raise HTTPException(status_code=422, detail="必须提供 expected_version")
    try:
        saved = await rules_mod.save_rules(
            payload.get("rules"), expected_version=expected
        )
    except Exception as exc:  # noqa: BLE001
        raise _rule_error(exc) from exc
    return envelope(saved)


@router.post("/rules/reset")
async def reset_rules(
    request: Request, expected_version: int | None = Query(default=None)
) -> dict[str, Any]:
    await require_operator(request)
    try:
        saved = await rules_mod.reset_rules(expected_version=expected_version)
    except Exception as exc:  # noqa: BLE001
        raise _rule_error(exc) from exc
    return envelope(saved)


@router.post("/rules/test")
async def test_rules(request: Request) -> dict[str, Any]:
    """试跑当前规则与指标：不写状态、不发通知。"""
    await require_operator(request)
    return envelope(await get_evaluator().preview())


@router.patch("/rules/{rule_id}")
async def patch_rule(
    rule_id: str,
    payload: dict[str, Any],
    request: Request,
    agent_code: str = Query(default=""),
    expected_version: int | None = Query(default=None),
) -> dict[str, Any]:
    await require_operator(request)
    try:
        saved = await rules_mod.patch_rule(
            rule_id,
            _rule_payload(payload),
            agent_code=agent_code,
            expected_version=_expected_version(payload, expected_version),
        )
    except Exception as exc:  # noqa: BLE001
        raise _rule_error(exc) from exc
    return envelope(saved)


@router.delete("/rules/{rule_id}")
async def delete_rule(
    rule_id: str,
    request: Request,
    agent_code: str = Query(default=""),
    expected_version: int | None = Query(default=None),
) -> dict[str, Any]:
    await require_operator(request)
    try:
        saved = await rules_mod.delete_rule(
            rule_id, agent_code=agent_code, expected_version=expected_version
        )
    except Exception as exc:  # noqa: BLE001
        raise _rule_error(exc) from exc
    return envelope(saved)
