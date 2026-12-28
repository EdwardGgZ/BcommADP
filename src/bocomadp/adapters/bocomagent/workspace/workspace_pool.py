"""Workspace 池公共组件：池大小热层读取与 owner 稳定标签。

K8s SharedPvc 管理器与本地 Docker 池管理器共用这里的语义，避免两份实现
在缓存 TTL、默认值回退和标签匹配上漂移。

``owner_hash_label`` 把 workspace 归属键（agent_code 或
``orchestration:{intent_type}``）映射为固定长度安全标签。K8s 的
``_k8s_safe_label`` 会把冒号等字符替换为连字符且截断到 63 字符，存在
``orchestration:DEAL`` 与 agent_code ``orchestration-DEAL`` 碰撞的风险；
资源标签与清理选择器统一改用该 hash 值，可读名称仍可保留在展示字段。
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Any

POOL_OWNER_HASH_LABEL = "agentscope.owner_hash"
POOL_LABEL = "agentscope.pool"
POOL_AGENT_LABEL = "agentscope.pool.agent"
POOL_SCOPE_LABEL = "agentscope.pool.scope"


def owner_hash_label(owner: str) -> str:
    """owner 归属键 → 固定长度安全标签（无字符集/截断碰撞）。"""
    return hashlib.blake2b(
        str(owner or "").encode("utf-8"), digest_size=16
    ).hexdigest()


def physical_owner_key(user_id: str, owner: str) -> str:
    """把 (用户, 配置归属键) 组合成物理池归属键 ``user::owner``。

    并发配置键（裸 ``agent_code`` / ``orchestration:*`` / ``debug:{user}``）
    用于审核员按目标配置并发与运行时热层读取，必须保持不含用户维度；
    而 PVC / 容器池 / 卷是物理隔离边界，需按用户拆开——同一智能体不同
    用户的会话落到各自的池与卷。原平台以 ``hash(user::agent)`` 命名 PVC，
    此处沿用同一口径，仅把 hash 计算留给各 manager 的命名函数。

    调试池 owner（``debug:{user}``）已自带用户维度，再拼一次 user 只是
    冗余、不改变隔离语义；为口径统一仍统一走此函数。
    """
    user = str(user_id or "anonymous").strip() or "anonymous"
    return f"{user}::{str(owner or '').strip() or 'agent'}"


_gateway_locks: dict[str, asyncio.Lock] = {}


def gateway_start_lock(resource_key: str) -> asyncio.Lock:
    """同一池容器的网关启动/重启单飞锁（按资源键串行）。"""
    lock = _gateway_locks.get(resource_key)
    if lock is None:
        lock = asyncio.Lock()
        _gateway_locks[resource_key] = lock
    return lock


class PoolSizeResolver:
    """读 Redis 热层 ``agentscope:pool:{owner}.containers``（场景容器配额）。

    短 TTL 进程内缓存 + 懒加载长连接；Redis 不可用时回退默认值。槽位模式下
    容器配额闸门由 SlotPool 承担，本解析器服务非槽位模式的池大小路由。
    """

    def __init__(
        self,
        default: int,
        *,
        redis_host: str = "localhost",
        redis_port: int = 6379,
        redis_password: str = "",
        cache_ttl: float = 5.0,
        debug_default: int | None = None,
    ) -> None:
        self._default = int(default)
        # 调试池（debug）无热层配置时使用独立配额，与业务池默认值解耦。
        self._debug_default = (
            int(debug_default) if debug_default is not None else int(default)
        )
        self._redis_host = redis_host
        self._redis_port = redis_port
        self._redis_password = redis_password or ""
        self._cache_ttl = cache_ttl
        self._client: Any = None
        self._lock = asyncio.Lock()
        self._cache: dict[str, tuple[float, int]] = {}

    async def _redis(self) -> Any:
        if self._client is None:
            async with self._lock:
                if self._client is None:
                    import redis.asyncio as aioredis

                    self._client = aioredis.Redis(
                        host=self._redis_host,
                        port=self._redis_port,
                        password=self._redis_password or None,
                        socket_connect_timeout=2,
                        socket_timeout=2,
                    )
        return self._client

    async def get(self, owner: str) -> int:
        now = time.monotonic()
        cached = self._cache.get(owner)
        if cached is not None and now - cached[0] < self._cache_ttl:
            return cached[1]
        try:
            client = await self._redis()
            raw = await client.hget(
                f"agentscope:pool:{owner}", "containers"
            )
            if raw is None and self._is_debug(owner):
                # 调试池容器配额在全局设置热层，键名 debug_containers。
                raw = await client.hget(
                    "agentscope:chat_concurrency:global",
                    "debug_containers",
                )
            if raw is not None:
                value = int(raw)
                self._cache[owner] = (now, value)
                return value
        except Exception:  # noqa: BLE001 - Redis 不可用回退默认
            pass
        return self._default_for(owner)

    @staticmethod
    def _is_debug(owner: str) -> bool:
        value = str(owner or "").strip()
        return value == "debug" or value.startswith("debug:")

    def _default_for(self, owner: str) -> int:
        if self._is_debug(owner):
            return self._debug_default
        return self._default

    def invalidate(self, owner: str) -> None:
        self._cache.pop(owner, None)

    def invalidate_all(self) -> None:
        self._cache.clear()

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:  # noqa: BLE001
                pass
            self._client = None


__all__ = [
    "POOL_LABEL",
    "POOL_AGENT_LABEL",
    "POOL_SCOPE_LABEL",
    "POOL_OWNER_HASH_LABEL",
    "owner_hash_label",
    "physical_owner_key",
    "gateway_start_lock",
    "PoolSizeResolver",
]
