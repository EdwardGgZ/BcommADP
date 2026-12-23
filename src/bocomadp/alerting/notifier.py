"""告警通知：webhook（通用 JSON），字段白名单 + 冷却去重。

- 未配置 ``ADP_ALERT_WEBHOOK_URL`` 时只记日志，不视为失败；
- 只发白名单字段（内部维度如 ``detail`` 里的用户标识不进载荷）；
- 文本截断，避免把长错误原文推到外部渠道；
- 发送失败只告警，不影响评估主流程。
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from . import signals
from .config import AlertingSettings

logger = logging.getLogger("bocomadp.alerting.notifier")

#: 允许进入通知载荷的字段
_PAYLOAD_FIELDS = (
    "fingerprint",
    "rule_id",
    "rule_name",
    "metric",
    "scope",
    "severity",
    "status",
    "value",
    "threshold",
    "op",
    "message",
    "occurrences",
    "first_seen_at",
    "last_seen_at",
)
_MAX_TEXT = 500


def _clip(value: Any) -> Any:
    if isinstance(value, str) and len(value) > _MAX_TEXT:
        return value[:_MAX_TEXT] + "…"
    return value


def build_payload(event: str, alert: dict[str, Any]) -> dict[str, Any]:
    """构造通知载荷（只含白名单字段）。"""
    body = {key: _clip(alert.get(key)) for key in _PAYLOAD_FIELDS if key in alert}
    return {"event": event, "sent_at": alert.get("updated_at"), "alert": body}


async def notify(
    event: str,
    alert: dict[str, Any],
    *,
    settings: AlertingSettings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> bool:
    """发送一条通知；返回是否真正发出（未配 webhook / 冷却期内返回 False）。"""
    cfg = settings or AlertingSettings.from_env()
    if "cooldown_minutes" in alert:
        cooldown = float(alert.get("cooldown_minutes") or 0) * 60.0
    else:
        cooldown = float(cfg.cooldown_minutes) * 60.0
    fp = str(alert.get("fingerprint") or "")
    # cooldown<=0（如恢复通知）不去重，避免恢复被同指纹的触发冷却吞掉。
    if fp and cooldown > 0:
        if not await signals.claim_notify(fp, cooldown_seconds=cooldown):
            return False
    if not cfg.webhook_url:
        logger.warning(
            "[Alert] %s rule=%s scope=%s value=%s（未配置 webhook，仅记录）",
            event,
            alert.get("rule_id"),
            alert.get("scope"),
            alert.get("value"),
        )
        return False
    payload = build_payload(event, alert)
    try:
        async with httpx.AsyncClient(
            timeout=cfg.webhook_timeout_seconds, transport=transport
        ) as client:
            response = await client.post(cfg.webhook_url, json=payload)
            response.raise_for_status()
    except Exception:  # noqa: BLE001 - 通知失败不影响评估
        logger.warning(
            "alerting notifier: send failed (rule=%s)", alert.get("rule_id"),
            exc_info=True,
        )
        return False
    return True


__all__ = ["build_payload", "notify"]
