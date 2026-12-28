"""预警告警运行配置（部署参数 ``ADP_ALERT_*``）。

预警系统全链路 fail-open：配置缺失/非法一律回退默认值，绝不因预警配置
导致服务启动失败。阈值默认值对应本期需求：

- 并发水位 ≥ 80% → 预警；≥ 100% → 告警；
- loop 进度 ≥ 80% → 预警；触发最大 loop → 告警；
- 首 token 延迟 ≥ 3000ms → 预警；
- 工具调用失败 / 知识库检索失败 → 告警。
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env_float(name: str, default: float) -> float:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class AlertingSettings:
    """预警配置；``from_env`` 永不抛异常。"""

    #: 是否启用周期评估（关闭时接口仍可读历史与规则，但不产生新告警）
    enabled: bool = True
    #: 评估周期（秒）
    interval_seconds: float = 30.0
    #: 信号统计窗口（分钟）：计数与水位 gauge 都按分钟桶聚合
    window_minutes: int = 5
    #: webhook 通知地址；为空只记日志
    webhook_url: str = ""
    webhook_timeout_seconds: float = 5.0
    #: 同一活跃告警重复 fired 通知的最小间隔（秒）；0 表示不抑制（仅部署参数，规则不含冷却字段）
    notify_cooldown_seconds: float = 300.0
    #: 历史告警保留条数（评估器按此裁剪）
    history_limit: int = 500
    #: 并发水位预警阈值（比例）
    concurrency_warn_ratio: float = 0.8
    #: loop 进度预警阈值（比例）
    loop_warn_ratio: float = 0.8
    #: 首 token 延迟预警阈值（毫秒）
    first_token_warn_ms: float = 3000.0

    @classmethod
    def from_env(cls) -> "AlertingSettings":
        return cls(
            enabled=_env_bool("ADP_ALERT_ENABLED", True),
            interval_seconds=max(1.0, _env_float("ADP_ALERT_INTERVAL_SECONDS", 30.0)),
            window_minutes=max(1, _env_int("ADP_ALERT_WINDOW_MINUTES", 5)),
            webhook_url=(os.getenv("ADP_ALERT_WEBHOOK_URL") or "").strip(),
            webhook_timeout_seconds=max(
                0.5, _env_float("ADP_ALERT_WEBHOOK_TIMEOUT", 5.0)
            ),
            notify_cooldown_seconds=max(
                0.0, _env_float("ADP_ALERT_NOTIFY_COOLDOWN_SECONDS", 300.0)
            ),
            history_limit=max(50, _env_int("ADP_ALERT_HISTORY_LIMIT", 500)),
            concurrency_warn_ratio=min(
                1.0, max(0.1, _env_float("ADP_ALERT_CONCURRENCY_WARN_RATIO", 0.8))
            ),
            loop_warn_ratio=min(
                1.0, max(0.1, _env_float("ADP_ALERT_LOOP_WARN_RATIO", 0.8))
            ),
            first_token_warn_ms=max(
                1.0, _env_float("ADP_ALERT_FIRST_TOKEN_WARN_MS", 3000.0)
            ),
        )


__all__ = ["AlertingSettings"]
