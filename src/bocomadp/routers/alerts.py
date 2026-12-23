"""平台预警告警管理路由。

读接口与写接口均要求运维权限（``require_operator`` = 审核员/管理员），
与并发配置接口同一口径；普通用户不暴露预警数据。

响应统一 ``{code, message, data}``（``code=0`` 成功）；错误语义：

- 401 未认证（平台路由统一依赖）；
- 403 无运维权限；
- 404 规则/告警不存在；
- 409 规则已存在 / 规则版本冲突；
- 422 字段级校验失败（未知指标、越界阈值、改身份字段等）。
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Query, Request

from ..alerting import metrics as metrics_mod
from ..alerting import rules as rules_mod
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


# ── 告警查询 ──────────────────────────────────────────────────────

@router.get("/active")
async def list_active_alerts(request: Request) -> dict[str, Any]:
    await require_operator(request)
    items = await store_mod.list_active()
    return envelope({"items": items, "total": len(items)})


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
    )
    return envelope(data)


@router.get("/metrics")
async def alert_metrics(request: Request) -> dict[str, Any]:
    """当前指标快照（含 ``data_available``：共享信号层不可用时为 false）。"""
    await require_operator(request)
    return envelope(await metrics_mod.collect())


@router.get("/metrics/catalog")
async def alert_metric_catalog(request: Request) -> dict[str, Any]:
    await require_operator(request)
    return envelope({"metrics": metrics_mod.METRIC_CATALOG})


# ── 告警处置 ──────────────────────────────────────────────────────

@router.post("/{alert_id}/ack")
async def ack_alert(alert_id: str, request: Request) -> dict[str, Any]:
    operator = await require_operator(request)
    alert = await store_mod.ack(alert_id, operator=operator)
    if alert is None:
        raise HTTPException(status_code=404, detail="活跃告警不存在")
    return envelope(alert)


@router.post("/{alert_id}/mute")
async def mute_alert(
    alert_id: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    operator = await require_operator(request)
    try:
        minutes = int(payload.get("minutes", 60))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="minutes 必须是整数") from exc
    if not 1 <= minutes <= 1440:
        raise HTTPException(status_code=422, detail="minutes 需在 1~1440 之间")
    alert = await store_mod.mute(alert_id, operator=operator, minutes=minutes)
    if alert is None:
        raise HTTPException(status_code=404, detail="活跃告警不存在")
    return envelope(alert)


@router.post("/evaluate")
async def evaluate_now(request: Request) -> dict[str, Any]:
    """手动触发一轮评估（写状态、发通知），用于变更窗口验证与排障。"""
    await require_operator(request)
    return envelope(await get_evaluator().evaluate_once())


# ── 规则管理 ──────────────────────────────────────────────────────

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
            payload, expected_version=_expected_version(payload, None)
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
            payload,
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
