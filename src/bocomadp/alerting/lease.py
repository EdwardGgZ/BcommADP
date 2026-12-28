"""预警评估器的跨副本租约。

多副本部署时每个进程都会启动周期评估；信号与告警状态跨副本共享，若无选主，
各副本会同时触发/恢复同一指纹并重复发送通知。评估器通过 Redis 原子租约
（``SET NX PX`` + 令牌 CAS 续约/释放）保证同一时刻仅一个副本写状态与发通知。
Redis 不可用时放行评估（fail-open，与信号层降级策略一致）。
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from ..adapters.bocomagent.concurrency import concurrency_config

logger = logging.getLogger("bocomadp.alerting.lease")

KEY = "bocomadp:alerts:evaluator_lease"

_RENEW_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('PEXPIRE', KEYS[1], ARGV[2])
end
return 0
"""

_RELEASE_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


async def _client() -> Any | None:
    try:
        return await concurrency_config.redis_client()
    except Exception:  # noqa: BLE001 - Redis 是可选热层
        logger.debug("alerting: lease redis unavailable", exc_info=True)
        return None


class EvaluatorLease:
    """跨副本评估租约；持约令牌确保不会误续/误释其他副本的租约。"""

    def __init__(self, ttl_ms: int = 120_000) -> None:
        self._ttl_ms = ttl_ms
        self._token = uuid.uuid4().hex

    async def acquire_or_renew(self) -> bool:
        """获取或续约；已被其他副本持有时返回 False。"""
        client = await _client()
        if client is None:
            return True
        try:
            if await client.set(KEY, self._token, nx=True, px=self._ttl_ms):
                return True
            return bool(
                await client.eval(_RENEW_LUA, 1, KEY, self._token, self._ttl_ms)
            )
        except Exception:  # noqa: BLE001 - 租约层故障不阻断评估
            logger.debug("alerting: lease acquire_or_renew failed", exc_info=True)
            return True

    async def release(self) -> None:
        """仅释放本令牌持有的租约。"""
        client = await _client()
        if client is None:
            return
        try:
            await client.eval(_RELEASE_LUA, 1, KEY, self._token)
        except Exception:  # noqa: BLE001
            logger.debug("alerting: lease release failed", exc_info=True)


__all__ = ["EvaluatorLease", "KEY"]
