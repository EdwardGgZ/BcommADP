"""预警评估器：周期任务 + 状态机（防抖 / 冷却 / 静默 / 恢复）。

每轮：读规则 → 采样指标 → 逐「规则 × 目标」推进状态机。

生命周期约束：

- **防抖**：连续命中 ``for_occurrences`` 次才触发；
- **冷却**：同指纹通知间隔 ≥ ``cooldown_minutes``（webhook 侧再抢一次分布式锁）；
- **静默**：``muted`` 状态在 ``muted_until`` 前不发通知，但仍刷新最近值；
- **恢复**：条件不再命中且**指标可用**时标记 ``resolved`` 并发一次恢复通知；
- **数据不可用**（``data_available=false``）时既不触发也不恢复——"没数据"
  不能被当成"已恢复"；
- 评估任务自身异常不崩，连续失败 3 次发一次自监控通知（每小时最多一次）。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Any

from . import metrics as metrics_mod
from . import notifier, rules as rules_mod, store
from .config import AlertingSettings

logger = logging.getLogger("bocomadp.alerting.evaluator")

_SELF_MONITOR_RULE = "alert_evaluator_unhealthy"
_FAILURE_THRESHOLD = 3
_SELF_MONITOR_INTERVAL = 3600.0


def agent_code_of(scope: str) -> str:
    """从目标 scope 推导智能体代码（用于匹配 ``scope=agent`` 例外规则）。"""
    text = str(scope or "").strip()
    if text.startswith("agent:"):
        return text[len("agent:"):]
    if text in ("", "global") or text.startswith("user:"):
        return ""
    if text.startswith("orchestration:"):
        return ""
    return text


def _message(rule: dict[str, Any], sample: dict[str, Any]) -> str:
    metric = rule.get("metric")
    value = sample.get("value")
    threshold = rule.get("threshold")
    scope = sample.get("scope")
    if metric == metrics_mod.METRIC_CONCURRENCY_UTILIZATION:
        running = sample.get("running")
        limit = sample.get("limit")
        return (
            f"{rule.get('name')}：目标 {scope} 并发占用 "
            f"{int(running or 0)}/{int(limit or 0)}，水位 {value}"
        )
    if metric == metrics_mod.METRIC_FIRST_TOKEN_LATENCY_MS:
        return f"{rule.get('name')}：目标 {scope} 首 token 延迟 {value}ms（阈值 {threshold}ms）"
    if metric == metrics_mod.METRIC_LOOP_UTILIZATION:
        return f"{rule.get('name')}：目标 {scope} loop 进度 {value}（阈值 {threshold}）"
    return (
        f"{rule.get('name')}：目标 {scope} 指标 {metric} 当前值 {value}"
        f"（条件 {rule.get('op')} {threshold}）"
    )


class AlertEvaluator:
    """周期评估任务；``preview()`` 为不写状态、不发通知的试跑。"""

    def __init__(self, *, settings: AlertingSettings | None = None) -> None:
        self._settings = settings
        self._occurrences: dict[str, int] = {}
        self._task: asyncio.Task | None = None
        self._failures = 0
        self._last_self_monitor = 0.0

    @property
    def settings(self) -> AlertingSettings:
        return self._settings or AlertingSettings.from_env()

    async def evaluate_once(self, *, dry_run: bool = False) -> dict[str, Any]:
        """跑一轮评估，返回本轮结果摘要。"""
        settings = self.settings
        versioned = await rules_mod.load_rules_versioned()
        rule_list: list[dict[str, Any]] = versioned["rules"]
        snapshot = await metrics_mod.collect()
        data_available = bool(snapshot.get("data_available"))
        samples: list[dict[str, Any]] = snapshot.get("samples") or []

        fired: list[dict[str, Any]] = []
        resolved: list[dict[str, Any]] = []
        evaluated: set[str] = set()

        for sample in samples:
            metric = sample.get("metric")
            scope = str(sample.get("scope") or "global")
            agent_code = agent_code_of(scope)
            for rule_id in {rule.get("rule_id") for rule in rule_list}:
                rule = rules_mod.select_rule(rule_list, str(rule_id), agent_code)
                if rule is None or rule.get("metric") != metric:
                    continue
                fp = store.fingerprint(str(rule_id), scope)
                evaluated.add(fp)
                if not rule.get("enabled", True):
                    continue
                hit = rules_mod.evaluate_condition(rule, sample.get("value"))
                if hit is None:
                    # 指标不可用：既不触发也不恢复
                    continue
                if hit:
                    count = self._occurrences.get(fp, 0) + 1
                    self._occurrences[fp] = count
                    if count < int(rule.get("for_occurrences", 1)):
                        continue
                    message = _message(rule, sample)
                    item = {
                        "fingerprint": fp,
                        "rule_id": rule_id,
                        "rule_name": rule.get("name"),
                        "metric": metric,
                        "scope": scope,
                        "severity": rule.get("severity"),
                        "value": sample.get("value"),
                        "threshold": rule.get("threshold"),
                        "op": rule.get("op"),
                        "message": message,
                        "occurrences": count,
                        "cooldown_minutes": rule.get("cooldown_minutes"),
                        "status": store.STATUS_ACTIVE,
                    }
                    if dry_run:
                        fired.append(item)
                        continue
                    alert = await store.open_or_update(
                        fp,
                        rule=rule,
                        scope=scope,
                        value=sample.get("value"),
                        message=message,
                        occurrences=count,
                        detail={
                            "running": sample.get("running"),
                            "limit": sample.get("limit"),
                            "dimension": (sample.get("detail") or {}).get("dimension"),
                        },
                    )
                    alert["cooldown_minutes"] = rule.get("cooldown_minutes")
                    fired.append(alert)
                    if alert.get("status") != store.STATUS_MUTED:
                        await notifier.notify("alert.fired", alert, settings=settings)
                    await store.mark_notified(str(alert.get("id")))
                else:
                    self._occurrences.pop(fp, None)
                    if dry_run:
                        continue
                    existing = await store.find_open(fp)
                    if existing is not None:
                        closed = await store.resolve(
                            fp, message=f"{rule.get('name')}：已恢复"
                        )
                        if closed is not None:
                            resolved.append(closed)
                            closed["cooldown_minutes"] = 0
                            await notifier.notify(
                                "alert.resolved", closed, settings=settings
                            )

        stale: list[dict[str, Any]] = []
        if not dry_run and data_available:
            # 本轮未评估到的活跃告警：目标已无数据（占用归零/窗口滑出）视为恢复。
            for alert in await store.list_active():
                fp = str(alert.get("fingerprint") or "")
                if fp in evaluated:
                    continue
                self._occurrences.pop(fp, None)
                closed = await store.resolve(fp, message="指标已回落：自动恢复")
                if closed is not None:
                    stale.append(closed)
                    closed["cooldown_minutes"] = 0
                    await notifier.notify("alert.resolved", closed, settings=settings)

        if not dry_run:
            with contextlib.suppress(Exception):
                await store.prune()

        return {
            "dry_run": dry_run,
            "rules_version": versioned.get("version"),
            "data_available": data_available,
            "evaluated": sorted(evaluated),
            "fired": fired,
            "resolved": [*resolved, *stale],
            "generated_at": snapshot.get("generated_at"),
        }

    async def preview(self) -> dict[str, Any]:
        """试跑：不写状态、不发通知。"""
        return await self.evaluate_once(dry_run=True)

    async def _self_monitor(self, error: BaseException) -> None:
        self._failures += 1
        if self._failures < _FAILURE_THRESHOLD:
            return
        now = time.monotonic()
        if now - self._last_self_monitor < _SELF_MONITOR_INTERVAL:
            return
        self._last_self_monitor = now
        await notifier.notify(
            "alert.evaluator_unhealthy",
            {
                "fingerprint": _SELF_MONITOR_RULE,
                "rule_id": _SELF_MONITOR_RULE,
                "rule_name": "预警评估任务异常",
                "metric": "evaluator_failures",
                "scope": "global",
                "severity": "critical",
                "status": store.STATUS_ACTIVE,
                "value": self._failures,
                "threshold": _FAILURE_THRESHOLD,
                "op": ">=",
                "message": f"预警评估连续失败 {self._failures} 次：{error}",
                "occurrences": self._failures,
                "cooldown_minutes": 60,
            },
            settings=self.settings,
        )

    async def run_forever(self) -> None:
        """周期评估；单轮异常只告警，不终止任务。"""
        settings = self.settings
        while True:
            try:
                await self.evaluate_once()
                self._failures = 0
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 评估任务不许崩
                logger.warning("alerting evaluator: iteration failed", exc_info=True)
                with contextlib.suppress(Exception):
                    await self._self_monitor(exc)
            await asyncio.sleep(settings.interval_seconds)

    def start(self) -> None:
        if not self.settings.enabled:
            logger.info("alerting evaluator disabled by ADP_ALERT_ENABLED")
            return
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self.run_forever())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task


_evaluator: AlertEvaluator | None = None


def get_evaluator() -> AlertEvaluator:
    """进程内单例评估器（启动步骤与接口共用）。"""
    global _evaluator
    if _evaluator is None:
        _evaluator = AlertEvaluator()
    return _evaluator


def reset_evaluator() -> None:
    """测试用：重置单例。"""
    global _evaluator
    _evaluator = None


__all__ = [
    "AlertEvaluator",
    "agent_code_of",
    "get_evaluator",
    "reset_evaluator",
]
