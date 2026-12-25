"""会话运行目标绑定：平台侧真源 + 进程内短缓存。

一次会话绑定一个运行目标（agent_code 或编排 intent_type），用于：
- 并发闸机解析目标（含不带编排头的后续请求、意图路由请求）；
- workspace 池/卷归属解析（上传、产物、HITL 续跑与聊天保持一致）；
- 会话删除时清理（可由入口中间件按同一真源回收）。

真源存平台产品仓储 ``platform_session_targets``（``session_id`` 唯一），
Redis 不再承担会话映射职责，避免 TTL 旁路与静默过期。
"""
from __future__ import annotations

import logging
import time

from .concurrency_target import TARGET_AGENT, normalize_target

logger = logging.getLogger("bocomadp.session_targets")

DOMAIN = "session_targets"
CACHE_TTL_SECONDS = 30.0

FIELD_POOL_CLASS = "pool_class"
FIELD_POOL_OWNER = "pool_owner"
POOL_CLASS_BUSINESS = "business"
POOL_CLASS_DEBUG = "debug"

# session_id -> (expire_monotonic, binding | None)
# binding: (target_type, target_code, pool_class, pool_owner)
_Binding = tuple[str, str, str, str]
_cache: dict[str, tuple[float, _Binding | None]] = {}


def invalidate_cache(session_id: str | None = None) -> None:
    if session_id is None:
        _cache.clear()
    else:
        _cache.pop(session_id, None)


def _new_id() -> str:
    from ....products.store import new_id

    return new_id()


def _now_iso() -> str:
    from ....products.store import now_iso

    return now_iso()


async def bind_session_target(
    *,
    user_id: str,
    session_id: str,
    target_type: str,
    target_code: str,
    pool_class: str = POOL_CLASS_BUSINESS,
    pool_owner: str = "",
) -> tuple[str, str]:
    """写入/更新会话目标绑定；返回规范化后的目标。

    ``pool_class`` / ``pool_owner`` 在会话创建时判定一次并落 payload，
    供 workspace 归属解析读取，避免热路径重复查询发布状态。
    """
    normalized_type, normalized_code = normalize_target(
        target_type, target_code
    )
    session = str(session_id or "").strip()
    if not session:
        raise ValueError("session_id 不能为空")
    normalized_class = (
        pool_class if pool_class in (POOL_CLASS_BUSINESS, POOL_CLASS_DEBUG)
        else POOL_CLASS_BUSINESS
    )
    normalized_owner = str(pool_owner or "").strip()
    payload = {
        FIELD_POOL_CLASS: normalized_class,
        FIELD_POOL_OWNER: normalized_owner,
    }
    from ....products.store import get_product_repository

    repo = get_product_repository()
    records = await repo.list(DOMAIN, filters={"session_id": session})
    if records:
        await repo.update(
            DOMAIN,
            records[0]["id"],
            {
                "target_type": normalized_type,
                "target_code": normalized_code,
                "payload": payload,
            },
        )
    else:
        await repo.insert(
            DOMAIN,
            {
                "id": _new_id(),
                "user_id": str(user_id or ""),
                "session_id": session,
                "target_type": normalized_type,
                "target_code": normalized_code,
                "payload": payload,
                "created_at": _now_iso(),
                "updated_at": _now_iso(),
            },
        )
    binding = (
        normalized_type, normalized_code, normalized_class, normalized_owner
    )
    _cache[session] = (time.monotonic() + CACHE_TTL_SECONDS, binding)
    return (normalized_type, normalized_code)


async def _resolve_binding(session_id: str) -> _Binding | None:
    """读取完整会话绑定（含池归属）；无记录/异常返回 None。"""
    session = str(session_id or "").strip()
    if not session:
        return None
    cached = _cache.get(session)
    if cached is not None and cached[0] > time.monotonic():
        return cached[1]
    try:
        from ....products.store import get_product_repository

        repo = get_product_repository()
        records = await repo.list(DOMAIN, filters={"session_id": session})
        if not records:
            _cache[session] = (time.monotonic() + CACHE_TTL_SECONDS, None)
            return None
        record = records[0]
        binding: _Binding | None = None
        try:
            target_type, target_code = normalize_target(
                record.get("target_type") or TARGET_AGENT,
                record.get("target_code") or "",
            )
            payload = record.get("payload") or {}
            pool_class = str(
                payload.get(FIELD_POOL_CLASS) or POOL_CLASS_BUSINESS
            )
            pool_owner = str(payload.get(FIELD_POOL_OWNER) or "")
            binding = (
                target_type, target_code,
                pool_class if pool_class in (POOL_CLASS_BUSINESS, POOL_CLASS_DEBUG)
                else POOL_CLASS_BUSINESS,
                pool_owner,
            )
        except ValueError:
            logger.warning(
                "session_targets: invalid binding record session=%s",
                session,
            )
        _cache[session] = (time.monotonic() + CACHE_TTL_SECONDS, binding)
        return binding
    except Exception:  # noqa: BLE001 - 绑定读取失败不阻断请求
        logger.warning(
            "session_targets: resolve failed (session=%s)",
            session,
            exc_info=True,
        )
        return None


async def resolve_session_target(
    session_id: str,
) -> tuple[str, str] | None:
    """读取会话绑定的运行目标；无记录/异常返回 None。"""
    binding = await _resolve_binding(session_id)
    if binding is None:
        return None
    return (binding[0], binding[1])


def cached_pool_owner(session_id: str) -> str:
    """仅读进程内缓存的池归属键；不触发真源查询，供消息热路径使用。"""
    cached = _cache.get(str(session_id or "").strip())
    if cached is not None and cached[0] > time.monotonic() and cached[1]:
        return cached[1][3]
    return ""


async def resolve_pool_owner(session_id: str) -> str:
    """读取会话绑定的池归属键；无绑定或无 pool_owner 时返回空串。"""
    binding = await _resolve_binding(session_id)
    return binding[3] if binding is not None else ""


async def resolve_pool_class(
    session_id: str,
) -> str:
    """读取会话绑定的池类别；无绑定时回退业务池。"""
    binding = await _resolve_binding(session_id)
    return binding[2] if binding is not None else POOL_CLASS_BUSINESS


async def clear_session_target(session_id: str) -> None:
    """清除会话目标绑定（会话删除时调用）；失败只告警。"""
    session = str(session_id or "").strip()
    if not session:
        return
    _cache.pop(session, None)
    try:
        from ....products.store import get_product_repository

        repo = get_product_repository()
        for record in await repo.list(
            DOMAIN, filters={"session_id": session}
        ):
            await repo.delete(DOMAIN, record["id"])
    except Exception:  # noqa: BLE001
        logger.warning(
            "session_targets: clear failed (session=%s)",
            session,
            exc_info=True,
        )


__all__ = [
    "DOMAIN",
    "POOL_CLASS_BUSINESS",
    "POOL_CLASS_DEBUG",
    "bind_session_target",
    "resolve_session_target",
    "resolve_pool_owner",
    "resolve_pool_class",
    "clear_session_target",
    "invalidate_cache",
]
