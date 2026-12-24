"""预警指标采样：把信号与运行时状态折算成「指标 × 目标」的当前值。

指标字典（规则只能引用这里的指标，未知指标保存时拒绝）：

============================  ==========  ==========================================
指标                          类型        含义
============================  ==========  ==========================================
``concurrency_utilization``   gauge       并发水位 = 占用 ÷ 上限；上限 0（不限）时为 None
``concurrency_throttled``     counter     窗口内被并发闸机/槽位配额拒绝次数
``concurrency_fail_open``     counter     闸机异常导致限流失效放行次数
``loop_utilization``          gauge       窗口内最大 loop 进度 = cur_iter ÷ max_iters
``loop_exceeded``             counter     触发最大 loop 次数（ReAct 循环被截断）次数
``first_token_latency_ms``    gauge       窗口内最大首 token 延迟（毫秒）
``tool_call_failed``          counter     工具调用失败次数
``knowledge_search_failed``   counter     知识库/FAQ/联网检索失败次数
============================  ==========  ==========================================

「目标」= ``scope``：并发类按 ``user:{uid}`` / ``owner``（场景配额键）/ ``global``；
运行期类按 ``agent:{agent_code}``。指标值为 ``None`` 表示**数据不可用**，
评估器既不触发也不恢复（"没数据"不能当成"已恢复"）。
"""

from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from . import settings as settings_mod
from . import signals
from .config import AlertingSettings

logger = logging.getLogger("bocomadp.alerting.metrics")

METRIC_CONCURRENCY_UTILIZATION = "concurrency_utilization"
METRIC_CONCURRENCY_THROTTLED = "concurrency_throttled"
METRIC_CONCURRENCY_FAIL_OPEN = "concurrency_fail_open"
METRIC_LOOP_UTILIZATION = "loop_utilization"
METRIC_LOOP_EXCEEDED = "loop_exceeded"
METRIC_FIRST_TOKEN_LATENCY_MS = "first_token_latency_ms"
METRIC_TOOL_CALL_FAILED = "tool_call_failed"
METRIC_KNOWLEDGE_SEARCH_FAILED = "knowledge_search_failed"

#: 指标 → 说明（接口 ``available_metrics`` 直接返回）
METRIC_CATALOG: dict[str, dict[str, str]] = {
    METRIC_CONCURRENCY_UTILIZATION: {
        "type": "gauge",
        "unit": "ratio",
        "description": "并发水位（占用÷上限）；上限为 0（不限）时不计算",
    },
    METRIC_CONCURRENCY_THROTTLED: {
        "type": "counter",
        "unit": "count",
        "description": "窗口内被并发闸机或槽位配额拒绝的次数",
    },
    METRIC_CONCURRENCY_FAIL_OPEN: {
        "type": "counter",
        "unit": "count",
        "description": "闸机异常导致限流失效放行（fail-open）的次数",
    },
    METRIC_LOOP_UTILIZATION: {
        "type": "gauge",
        "unit": "ratio",
        "description": "窗口内最大 loop 进度（cur_iter÷max_iters）",
    },
    METRIC_LOOP_EXCEEDED: {
        "type": "counter",
        "unit": "count",
        "description": "达到最大 loop 次数（ReAct 循环被截断）的次数",
    },
    METRIC_FIRST_TOKEN_LATENCY_MS: {
        "type": "gauge",
        "unit": "ms",
        "description": "窗口内最大首 token 延迟（毫秒）",
    },
    METRIC_TOOL_CALL_FAILED: {
        "type": "counter",
        "unit": "count",
        "description": "工具调用失败次数",
    },
    METRIC_KNOWLEDGE_SEARCH_FAILED: {
        "type": "counter",
        "unit": "count",
        "description": "知识库/FAQ/联网检索失败次数",
    },
}

#: 全局维度指标：不允许按智能体配例外规则
GLOBAL_ONLY_METRICS = frozenset({METRIC_CONCURRENCY_FAIL_OPEN})


@dataclass(frozen=True)
class MetricSample:
    """一个「指标 × 目标」的当前值。"""

    metric: str
    scope: str
    value: float | None
    limit: float | None = None
    running: float | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _utilization(running: float, limit: float) -> float | None:
    if limit <= 0:
        return None
    return round(running / limit, 4)


async def _redis() -> Any | None:
    try:
        from ..adapters.bocomagent.concurrency import concurrency_config

        return await concurrency_config.redis_client()
    except Exception:  # noqa: BLE001
        logger.debug("alerting metrics: redis unavailable", exc_info=True)
        return None


async def _user_concurrency_samples() -> list[MetricSample]:
    """单用户对话防刷水位：读 ``agentscope:chat_running:user:*`` 未过期租约数。"""
    from ..adapters.bocomagent.concurrency import concurrency_config
    from ..adapters.bocomagent.concurrency.concurrency_target import (
        USER_RUNNING_PREFIX,
    )

    samples: list[MetricSample] = []
    try:
        limits = await concurrency_config.runtime_global_limits()
    except Exception:  # noqa: BLE001
        logger.debug("alerting metrics: read global limits failed", exc_info=True)
        return samples
    limit = int(limits.get(concurrency_config.FIELD_PER_USER_SESSIONS, 0) or 0)
    client = await _redis()
    if client is None:
        return samples
    now = time.time()
    try:
        keys = [key async for key in client.scan_iter(
            match=f"{USER_RUNNING_PREFIX}*", count=200
        )]
    except Exception:  # noqa: BLE001
        logger.debug("alerting metrics: scan user keys failed", exc_info=True)
        return samples
    for raw_key in keys:
        key = (
            raw_key.decode("utf-8", "replace")
            if isinstance(raw_key, bytes)
            else str(raw_key)
        )
        user_id = key[len(USER_RUNNING_PREFIX):]
        if not user_id:
            continue
        try:
            running = int(await client.zcount(key, now, "+inf"))
        except Exception:  # noqa: BLE001
            continue
        samples.append(
            MetricSample(
                metric=METRIC_CONCURRENCY_UTILIZATION,
                scope=f"user:{user_id}",
                value=_utilization(running, limit),
                limit=float(limit),
                running=float(running),
                detail={"dimension": "user"},
            )
        )
    return samples


async def _slot_concurrency_samples() -> list[MetricSample]:
    """场景容器配额水位与全局容器水位：读槽位账本快照。"""
    from ..adapters.bocomagent.concurrency import concurrency_config
    from ..adapters.bocomagent.session_slot import session_slot_workspace

    runtime = session_slot_workspace.current_slot_runtime()
    if runtime is None:
        return []
    try:
        snapshot = await runtime.snapshot()
    except Exception:  # noqa: BLE001
        logger.debug("alerting metrics: slot snapshot failed", exc_info=True)
        return []

    busy_by_owner: dict[str, int] = {}
    busy_total = 0
    for item in snapshot:
        if str(item.get("state")) != "busy":
            continue
        busy_total += 1
        owner = str(item.get("owner") or "").strip()
        if owner:
            busy_by_owner[owner] = busy_by_owner.get(owner, 0) + 1

    samples: list[MetricSample] = []
    for owner, running in sorted(busy_by_owner.items()):
        try:
            quota = int(await concurrency_config.scene_containers(owner))
        except Exception:  # noqa: BLE001
            continue
        samples.append(
            MetricSample(
                metric=METRIC_CONCURRENCY_UTILIZATION,
                scope=owner,
                value=_utilization(running, quota),
                limit=float(quota),
                running=float(running),
                detail={"dimension": "owner"},
            )
        )
    try:
        total = int(concurrency_config.max_containers())
    except Exception:  # noqa: BLE001
        total = 0
    samples.append(
        MetricSample(
            metric=METRIC_CONCURRENCY_UTILIZATION,
            scope="global",
            value=_utilization(busy_total, total),
            limit=float(total),
            running=float(busy_total),
            detail={"dimension": "global"},
        )
    )
    return samples


async def _signal_samples(*, window_minutes: int) -> list[MetricSample]:
    """把窗口内的计数/水位信号折算为指标样本。"""
    samples: list[MetricSample] = []
    counters = (
        (METRIC_CONCURRENCY_THROTTLED, signals.KIND_CONCURRENCY_THROTTLED),
        (METRIC_CONCURRENCY_FAIL_OPEN, signals.KIND_CONCURRENCY_FAIL_OPEN),
        (METRIC_LOOP_EXCEEDED, signals.KIND_LOOP_EXCEEDED),
        (METRIC_TOOL_CALL_FAILED, signals.KIND_TOOL_CALL_FAILED),
        (METRIC_KNOWLEDGE_SEARCH_FAILED, signals.KIND_KNOWLEDGE_SEARCH_FAILED),
    )
    for metric, kind in counters:
        for scope, value in (
            await signals.window_counters(kind, minutes=window_minutes)
        ).items():
            samples.append(
                MetricSample(metric=metric, scope=scope or "global", value=value)
            )
    gauges = (
        (METRIC_LOOP_UTILIZATION, signals.KIND_LOOP_UTILIZATION),
        (METRIC_FIRST_TOKEN_LATENCY_MS, signals.KIND_FIRST_TOKEN_LATENCY_MS),
    )
    for metric, kind in gauges:
        for scope, value in (
            await signals.window_gauges(kind, minutes=window_minutes)
        ).items():
            samples.append(
                MetricSample(metric=metric, scope=scope or "global", value=value)
            )
    return samples


async def collect() -> dict[str, Any]:
    """采集一轮指标快照。

    返回 ``{"data_available", "generated_at", "window_minutes", "samples", "thresholds"}``；
    ``data_available=False`` 表示共享信号层不可用，水位数据不可信（只含本地降级部分）。
    统计窗口取运行期可调参数（见 :mod:`.settings`），环境变量仅作默认回退。
    """
    settings = AlertingSettings.from_env()
    window_minutes = await settings_mod.load_window_minutes()
    available = await signals.redis_available()
    samples: list[MetricSample] = []
    for producer in (
        _user_concurrency_samples,
        _slot_concurrency_samples,
        lambda: _signal_samples(window_minutes=window_minutes),
    ):
        try:
            samples.extend(await producer())
        except Exception:  # noqa: BLE001 - 单个采集器失败不影响其余指标
            logger.warning(
                "alerting metrics: collector %s failed",
                getattr(producer, "__name__", producer),
                exc_info=True,
            )
    return {
        "data_available": available,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "window_minutes": window_minutes,
        "thresholds": {
            "concurrency_warn_ratio": settings.concurrency_warn_ratio,
            "loop_warn_ratio": settings.loop_warn_ratio,
            "first_token_warn_ms": settings.first_token_warn_ms,
        },
        "samples": [sample.to_dict() for sample in samples],
    }


__all__ = [
    "GLOBAL_ONLY_METRICS",
    "METRIC_CATALOG",
    "METRIC_CONCURRENCY_FAIL_OPEN",
    "METRIC_CONCURRENCY_THROTTLED",
    "METRIC_CONCURRENCY_UTILIZATION",
    "METRIC_FIRST_TOKEN_LATENCY_MS",
    "METRIC_KNOWLEDGE_SEARCH_FAILED",
    "METRIC_LOOP_EXCEEDED",
    "METRIC_LOOP_UTILIZATION",
    "METRIC_TOOL_CALL_FAILED",
    "MetricSample",
    "collect",
]
