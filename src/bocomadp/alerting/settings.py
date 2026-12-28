"""预警运行期可调参数存储：统计窗口 ``window_minutes``。

存平台仓储 ``alert_settings`` 域单行（``id="platform"``）；未配置、值非法或
读取失败时回落部署参数 ``ADP_ALERT_WINDOW_MINUTES``，保证预警链路 fail-open。
"""

from __future__ import annotations

import logging
from typing import Any

from ..products.store import get_product_repository, now_iso
from .config import AlertingSettings

logger = logging.getLogger("bocomadp.alerting.settings")

DOMAIN = "alert_settings"
SETTINGS_ID = "platform"
MIN_WINDOW_MINUTES = 1
MAX_WINDOW_MINUTES = 1440


class SettingsError(ValueError):
    """运行期预警配置校验失败（映射 422）。"""


def _env_window_minutes() -> int:
    value = AlertingSettings.from_env().window_minutes
    return max(MIN_WINDOW_MINUTES, min(MAX_WINDOW_MINUTES, value))


async def _read_record() -> dict[str, Any] | None:
    records = await get_product_repository().list(DOMAIN)
    return next((item for item in records if item.get("id") == SETTINGS_ID), None)


async def load_window_minutes() -> int:
    """读取生效统计窗口（分钟）；任何异常回落环境默认值。"""
    try:
        record = await _read_record()
    except Exception:  # noqa: BLE001 - 配置读取失败不阻断评估
        logger.debug("alerting settings: read failed, use env default", exc_info=True)
        return _env_window_minutes()
    if record is None:
        return _env_window_minutes()
    payload = record.get("payload") or {}
    try:
        value = int(payload.get("window_minutes"))
    except (TypeError, ValueError):
        return _env_window_minutes()
    if not MIN_WINDOW_MINUTES <= value <= MAX_WINDOW_MINUTES:
        return _env_window_minutes()
    return value


def _parse_window_minutes(value: Any) -> int:
    if value is None or isinstance(value, bool):
        raise SettingsError("window_minutes 必须是 1~1440 的整数")
    if isinstance(value, float) and not value.is_integer():
        raise SettingsError("window_minutes 必须是 1~1440 的整数")
    try:
        minutes = int(value)
    except (TypeError, ValueError) as exc:
        raise SettingsError("window_minutes 必须是 1~1440 的整数") from exc
    if not MIN_WINDOW_MINUTES <= minutes <= MAX_WINDOW_MINUTES:
        raise SettingsError(
            f"window_minutes 需在 {MIN_WINDOW_MINUTES}~{MAX_WINDOW_MINUTES} 之间"
        )
    return minutes


async def save_window_minutes(value: Any) -> int:
    """持久化更新统计窗口，返回生效值。"""
    minutes = _parse_window_minutes(value)
    repository = get_product_repository()
    now = now_iso()
    payload = {"window_minutes": minutes}
    existing = await _read_record()
    if existing is None:
        await repository.insert(
            DOMAIN,
            {
                "id": SETTINGS_ID,
                "user_id": "platform",
                "payload": payload,
                "created_at": now,
                "updated_at": now,
            },
        )
    else:
        await repository.update(
            DOMAIN,
            SETTINGS_ID,
            {"payload": payload, "updated_at": now},
        )
    return minutes


__all__ = [
    "DOMAIN",
    "MAX_WINDOW_MINUTES",
    "MIN_WINDOW_MINUTES",
    "SETTINGS_ID",
    "SettingsError",
    "load_window_minutes",
    "save_window_minutes",
]
