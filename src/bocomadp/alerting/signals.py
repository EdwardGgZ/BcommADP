"""预警告警信号采集层：只发信号，不做判断。

设计约束（与对话热路径的关系）：

- **fail-open**：任何异常只写 debug 日志，绝不向上抛，绝不影响对话；
- **多副本共享**：计数与水位 gauge 写 Redis 分钟桶，Redis 不可用时降级为
  进程内字典（键格式相同），接口仍可读，只是 ``data_available=false``；
- **写入 O(1)**：不解析日志、不落事件表，评估器按窗口聚合分钟桶。

键约定（``scope`` 允许含冒号，解析时从右往左切，最后一段是桶编号）::

    bocomadp:alerts:c:{kind}:{scope}:{epoch_minute}    计数（INCRBYFLOAT）
    bocomadp:alerts:g:{kind}:{scope}:{epoch_minute}    水位 gauge（窗口内取最大值）
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from .config import AlertingSettings

logger = logging.getLogger("bocomadp.alerting.signals")

PREFIX = "bocomadp:alerts"
BUCKET_TTL_SECONDS = 7200

#: fire-and-forget 埋点任务引用（防止任务被 GC 提前回收）
_BACKGROUND_TASKS: set[asyncio.Task] = set()

# ── 信号种类（采集侧与指标侧共用，避免字符串漂移）────────────────────
KIND_CONCURRENCY_THROTTLED = "concurrency_throttled"
KIND_CONCURRENCY_FAIL_OPEN = "concurrency_fail_open"
KIND_TOOL_CALL_FAILED = "tool_call_failed"
KIND_KNOWLEDGE_SEARCH_FAILED = "knowledge_search_failed"
KIND_LOOP_EXCEEDED = "loop_exceeded"
KIND_LOOP_UTILIZATION = "loop_utilization"
KIND_FIRST_TOKEN_LATENCY_MS = "first_token_latency_ms"

#: 进程内降级桶：``(kind, scope, bucket) -> value``
_LOCAL_COUNTERS: dict[tuple[str, str, int], float] = {}
_LOCAL_GAUGES: dict[tuple[str, str, int], float] = {}
_LOCAL_NOTIFIED: dict[str, float] = {}

_MAX_LOCAL_BUCKETS = 4096

_MAX_LUA = """
local current = redis.call('GET', KEYS[1])
if (not current) or (tonumber(ARGV[1]) > tonumber(current)) then
    redis.call('SET', KEYS[1], ARGV[1])
end
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[2]))
return 1
"""


def _bucket(now: float | None = None) -> int:
    return int((now if now is not None else time.time()) // 60)


def _key(kind: str, scope: str, bucket: int, *, gauge: bool) -> str:
    flag = "g" if gauge else "c"
    return f"{PREFIX}:{flag}:{kind}:{scope}:{bucket}"


def _parse_key(key: Any, kind: str, *, gauge: bool) -> tuple[str, int] | None:
    text = key.decode("utf-8", "replace") if isinstance(key, bytes) else str(key)
    flag = "g" if gauge else "c"
    head = f"{PREFIX}:{flag}:{kind}:"
    if not text.startswith(head):
        return None
    rest = text[len(head):]
    scope, _, bucket_raw = rest.rpartition(":")
    if not bucket_raw.isdigit():
        return None
    return scope, int(bucket_raw)


def _prune_local(store: dict[tuple[str, str, int], float], now: float) -> None:
    if len(store) <= _MAX_LOCAL_BUCKETS:
        return
    floor = _bucket(now) - 120
    for key in [k for k in store if k[2] < floor]:
        store.pop(key, None)


def _local_add(
    store: dict[tuple[str, str, int], float],
    kind: str,
    scope: str,
    bucket: int,
    value: float,
    *,
    max_mode: bool,
) -> None:
    key = (kind, scope, bucket)
    if max_mode:
        current = store.get(key)
        if current is None or value > current:
            store[key] = value
    else:
        store[key] = store.get(key, 0.0) + value


async def _redis() -> Any | None:
    """复用平台适配层的共享 Redis 客户端；不可用返回 None（降级本地桶）。"""
    try:
        from ..adapters.bocomagent.concurrency import concurrency_config

        return await concurrency_config.redis_client()
    except Exception:  # noqa: BLE001 - Redis 是可选热层
        logger.debug("alerting: redis unavailable", exc_info=True)
        return None


async def incr(kind: str, *, scope: str = "", amount: float = 1.0) -> None:
    """计数信号 +amount；永不抛异常。"""
    try:
        bucket = _bucket()
        client = await _redis()
        if client is None:
            _local_add(_LOCAL_COUNTERS, kind, scope, bucket, amount, max_mode=False)
            return
        try:
            key = _key(kind, scope, bucket, gauge=False)
            await client.incrbyfloat(key, float(amount))
            await client.expire(key, BUCKET_TTL_SECONDS)
        except Exception:  # noqa: BLE001 - 写失败降级本地桶，不丢信号
            logger.debug("alerting: incr failed (kind=%s)", kind, exc_info=True)
            _local_add(_LOCAL_COUNTERS, kind, scope, bucket, amount, max_mode=False)
    except Exception:  # noqa: BLE001 - 采集层兜底
        logger.debug("alerting: incr error (kind=%s)", kind, exc_info=True)


def emit_counter(kind: str, *, scope: str = "", amount: float = 1.0) -> None:
    """同步埋点入口：fire-and-forget，不阻塞对话热路径，永不抛异常。

    有事件循环时投递后台任务；无事件循环（同步单测/线程）时直接写本地桶。
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        _local_add(
            _LOCAL_COUNTERS, kind, scope, _bucket(), amount, max_mode=False
        )
        return
    try:
        task = loop.create_task(incr(kind, scope=scope, amount=amount))
        _BACKGROUND_TASKS.add(task)
        task.add_done_callback(_BACKGROUND_TASKS.discard)
    except Exception:  # noqa: BLE001
        logger.debug("alerting: emit counter failed (kind=%s)", kind, exc_info=True)


def emit_gauge(kind: str, value: float, *, scope: str = "") -> None:
    """同步埋点入口（水位/耗时）；语义同 :func:`emit_counter`。"""
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        _local_add(_LOCAL_GAUGES, kind, scope, _bucket(), numeric, max_mode=True)
        return
    try:
        task = loop.create_task(observe(kind, numeric, scope=scope))
        _BACKGROUND_TASKS.add(task)
        task.add_done_callback(_BACKGROUND_TASKS.discard)
    except Exception:  # noqa: BLE001
        logger.debug("alerting: emit gauge failed (kind=%s)", kind, exc_info=True)


async def observe(kind: str, value: float, *, scope: str = "") -> None:
    """水位/耗时类信号：窗口内取最大值；永不抛异常。"""
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return
    try:
        bucket = _bucket()
        client = await _redis()
        if client is None:
            _local_add(_LOCAL_GAUGES, kind, scope, bucket, numeric, max_mode=True)
            return
        try:
            key = _key(kind, scope, bucket, gauge=True)
            await client.eval(_MAX_LUA, 1, key, numeric, BUCKET_TTL_SECONDS)
        except Exception:  # noqa: BLE001
            logger.debug("alerting: observe failed (kind=%s)", kind, exc_info=True)
            _local_add(_LOCAL_GAUGES, kind, scope, bucket, numeric, max_mode=True)
    except Exception:  # noqa: BLE001
        logger.debug("alerting: observe error (kind=%s)", kind, exc_info=True)


def _window_bounds(minutes: int) -> tuple[int, int]:
    now_bucket = _bucket()
    return now_bucket - max(1, minutes) + 1, now_bucket


async def window_counters(kind: str, *, minutes: int | None = None) -> dict[str, float]:
    """窗口内按 scope 汇总计数信号。"""
    window = minutes or AlertingSettings.from_env().window_minutes
    low, high = _window_bounds(window)
    totals: dict[str, float] = {}
    for (local_kind, scope, bucket), value in list(_LOCAL_COUNTERS.items()):
        if local_kind != kind or not low <= bucket <= high:
            continue
        totals[scope] = totals.get(scope, 0.0) + value
    client = await _redis()
    if client is None:
        return totals
    try:
        async for key in client.scan_iter(
            match=f"{PREFIX}:c:{kind}:*", count=200
        ):
            parsed = _parse_key(key, kind, gauge=False)
            if parsed is None:
                continue
            scope, bucket = parsed
            if not low <= bucket <= high:
                continue
            raw = await client.get(key)
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            totals[scope] = totals.get(scope, 0.0) + value
    except Exception:  # noqa: BLE001 - 读失败仅返回已聚合的本地部分
        logger.debug("alerting: window counters failed (kind=%s)", kind, exc_info=True)
    return totals


async def window_gauges(kind: str, *, minutes: int | None = None) -> dict[str, float]:
    """窗口内按 scope 取水位/耗时最大值。"""
    window = minutes or AlertingSettings.from_env().window_minutes
    low, high = _window_bounds(window)
    peaks: dict[str, float] = {}
    for (local_kind, scope, bucket), value in list(_LOCAL_GAUGES.items()):
        if local_kind != kind or not low <= bucket <= high:
            continue
        if scope not in peaks or value > peaks[scope]:
            peaks[scope] = value
    client = await _redis()
    if client is None:
        return peaks
    try:
        async for key in client.scan_iter(
            match=f"{PREFIX}:g:{kind}:*", count=200
        ):
            parsed = _parse_key(key, kind, gauge=True)
            if parsed is None:
                continue
            scope, bucket = parsed
            if not low <= bucket <= high:
                continue
            raw = await client.get(key)
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            if scope not in peaks or value > peaks[scope]:
                peaks[scope] = value
    except Exception:  # noqa: BLE001
        logger.debug("alerting: window gauges failed (kind=%s)", kind, exc_info=True)
    return peaks


async def redis_available() -> bool:
    """信号共享层是否可用；False 时指标快照带 ``data_available=false``。"""
    client = await _redis()
    if client is None:
        return False
    try:
        await client.ping()
        return True
    except Exception:  # noqa: BLE001
        return False


async def claim_notify(fingerprint: str, *, cooldown_seconds: float) -> bool:
    """通知去重：抢到锁才允许发送。Redis 不可用退化为本副本冷却（宁可重复不漏报）。"""
    now = time.time()
    key = f"{PREFIX}:notified:{fingerprint}"
    local_until = _LOCAL_NOTIFIED.get(fingerprint, 0.0)
    if local_until > now:
        return False
    client = await _redis()
    if client is None:
        _LOCAL_NOTIFIED[fingerprint] = now + cooldown_seconds
        return True
    try:
        claimed = await client.set(key, "1", nx=True, ex=int(max(1, cooldown_seconds)))
        if claimed:
            _LOCAL_NOTIFIED[fingerprint] = now + cooldown_seconds
            return True
        return False
    except Exception:  # noqa: BLE001 - 去重层故障按本副本冷却处理
        logger.debug("alerting: claim notify failed", exc_info=True)
        _LOCAL_NOTIFIED[fingerprint] = now + cooldown_seconds
        return True


def reset_local() -> None:
    """测试用：清空进程内降级桶与通知冷却。"""
    _LOCAL_COUNTERS.clear()
    _LOCAL_GAUGES.clear()
    _LOCAL_NOTIFIED.clear()


__all__ = [
    "KIND_CONCURRENCY_FAIL_OPEN",
    "KIND_CONCURRENCY_THROTTLED",
    "KIND_FIRST_TOKEN_LATENCY_MS",
    "KIND_KNOWLEDGE_SEARCH_FAILED",
    "KIND_LOOP_EXCEEDED",
    "KIND_LOOP_UTILIZATION",
    "KIND_TOOL_CALL_FAILED",
    "PREFIX",
    "claim_notify",
    "emit_counter",
    "emit_gauge",
    "incr",
    "observe",
    "redis_available",
    "reset_local",
    "window_counters",
    "window_gauges",
]
