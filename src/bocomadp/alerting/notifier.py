"""告警通知：webhook（通用 JSON），字段白名单。

- 未配置 ``ADP_ALERT_WEBHOOK_URL`` 时只记日志，不视为失败；
- 只发白名单字段（内部维度如 ``detail`` 里的用户标识不进载荷）；
- 文本截断，避免把长错误原文推到外部渠道；
- 发送失败只告警，不影响评估主流程。
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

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
    "first_seen_at",
    "last_seen_at",
)
_MAX_TEXT = 500

#: 复用连接池，避免每次告警都重建 TCP/TLS 连接；测试注入 transport 时走独立客户端。
_CLIENTS: dict[float, httpx.AsyncClient] = {}


async def _shared_client(timeout: float) -> httpx.AsyncClient:
    client = _CLIENTS.get(timeout)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(timeout=timeout)
        _CLIENTS[timeout] = client
    return client


async def close_clients() -> None:
    """释放共享通知客户端（评估器停机时调用）。"""
    clients = list(_CLIENTS.values())
    _CLIENTS.clear()
    for client in clients:
        await client.aclose()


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
    """发送一条通知；返回是否真正发出（未配 webhook 返回 False）。"""
    cfg = settings or AlertingSettings.from_env()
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
        if transport is not None:
            async with httpx.AsyncClient(
                timeout=cfg.webhook_timeout_seconds, transport=transport
            ) as client:
                response = await client.post(cfg.webhook_url, json=payload)
        else:
            client = await _shared_client(cfg.webhook_timeout_seconds)
            response = await client.post(cfg.webhook_url, json=payload)
        response.raise_for_status()
    except Exception:  # noqa: BLE001 - 通知失败不影响评估
        logger.warning(
            "alerting notifier: send failed (rule=%s)", alert.get("rule_id"),
            exc_info=True,
        )
        return False
    return True


__all__ = ["build_payload", "close_clients", "notify"]
