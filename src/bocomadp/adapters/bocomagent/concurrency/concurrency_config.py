"""并发配置端口：单一真源 → 两个执行热层。

数据模型（对齐原平台两维度，互不混用）：

- 真源：平台 ``concurrency_limits`` 域，一条记录一个并发目标
  （``target_type`` = ``agent`` | ``orchestration``，``target_code`` 为
  ``agent_code`` 或编排 ``intent_type``），``payload`` 规范化为
  ``max_running``（/chat 同时输出路数）与 ``max_active_pods``（沙箱池大小），
  未配置字段回退全局默认；显式 ``0`` 表示不限/不池化。
- 热层 A：Redis Hash ``agentscope:chat_concurrency:{owner}`` 的 ``max_running``
  字段，供入口并发闸机读取。
- 热层 B：Redis Hash ``agentscope:pool:{owner}`` 的 ``max_active_pods`` 字段，
  供 workspace manager 的池路由读取。

``owner`` 与键约定见 :mod:`.concurrency_target`：agent 保持原平台兼容的裸
``agent_code``，编排为 ``orchestration:{intent_type}``。该 owner 是并发配置
键（不含用户维度，审核员按目标配置）；workspace 的物理池/PVC 归属键由
:func:`.workspace_pool.physical_owner_key` 在 owner 前拼 user 维度得到，两者
职责分离，编排的池大小仍独立于参与图智能体。

写入路径集中在 :func:`save_concurrency` / :func:`delete_concurrency`：
先写真源，再尽力同步两个热层（Redis 异常不回滚真源、只记录状态），
并让 manager 缓存失效立即生效。启动期 :func:`sync_runtime` 把真源
全量回填到两个热层。读取侧（闸机 / manager）只读热层，不查真源。

本模块只依赖平台仓储与 SDK 共享 Redis 客户端，不改 SDK whl。
"""
from __future__ import annotations

import logging
from typing import Any

from .concurrency_target import (
    TARGET_AGENT,
    TARGET_ORCHESTRATION,
    chat_concurrency_key,
    normalize_target,
    owner_key,
    pool_key,
)

logger = logging.getLogger("bocomadp.concurrency_config")

DOMAIN = "concurrency_limits"
SETTINGS_DOMAIN = "concurrency_settings"
SETTINGS_ID = "platform"
FIELD_MAX_RUNNING = "max_running"
FIELD_MAX_ACTIVE_PODS = "max_active_pods"
FIELD_GLOBAL_MAX_RUNNING = "global_max_running"
FIELD_MAX_RUNNING_PER_USER = "max_running_per_user"
FIELD_DEBUG_POOL_MAX_RUNNING = "debug_pool_max_running"
FIELD_DEBUG_POOL_MAX_ACTIVE_PODS = "debug_pool_max_active_pods"
FIELD_BUSINESS_POOL_MAX_ACTIVE_PODS = "business_pool_max_active_pods"
GLOBAL_RUNTIME_KEY = "agentscope:chat_concurrency:global"


async def _redis() -> Any | None:
    """取项目共享 Redis 客户端；不可用返回 None（热层同步降级）。"""
    try:
        from bocomagent.dao.redis_client import get_redis_client

        rc = await get_redis_client()
        return getattr(rc, "client", None)
    except Exception:  # noqa: BLE001 - Redis 是热层，失败不影响真源
        logger.warning("concurrency_config: redis unavailable", exc_info=True)
        return None


async def redis_client() -> Any | None:
    """供闸机等读取侧复用的 Redis 客户端入口。"""
    return await _redis()


async def is_agent_approved(agent_code: str) -> bool:
    """智能体并发配置审批门禁：以平台市场 published 名单为准。"""
    from ....products.market import is_agent_published

    return await is_agent_published(agent_code)


def _default_global_values() -> dict[str, int]:
    return {
        FIELD_GLOBAL_MAX_RUNNING: platform_global_max_running(),
        FIELD_MAX_RUNNING_PER_USER: platform_max_running_per_user(),
        FIELD_DEBUG_POOL_MAX_RUNNING: debug_pool_max_running(),
        FIELD_DEBUG_POOL_MAX_ACTIVE_PODS: debug_pool_max_active_pods(),
        FIELD_BUSINESS_POOL_MAX_ACTIVE_PODS: business_pool_max_active_pods(),
    }


def _validate_global_relation(values: dict[str, int]) -> None:
    """每用户上限不得高于全局上限；0 表示不限，不参与比较。"""
    total = values[FIELD_GLOBAL_MAX_RUNNING]
    per_user = values[FIELD_MAX_RUNNING_PER_USER]
    if total > 0 and per_user > total:
        raise ValueError("单用户并发上限不能大于全局并发上限（0 表示不限）")


async def runtime_global_limits() -> dict[str, int]:
    """闸机热层：优先读 Redis，不可用时回退平台配置默认。"""
    values = _default_global_values()
    client = await _redis()
    if client is None:
        return values
    try:
        for field in _ALLOWED_GLOBAL_FIELDS:
            raw = await client.hget(GLOBAL_RUNTIME_KEY, field)
            if raw is not None:
                values[field] = _parse_value(raw, field)
    except Exception:  # noqa: BLE001 - 热层异常回退配置默认
        logger.warning(
            "concurrency_config: read global limits failed, use defaults",
            exc_info=True,
        )
    return values


async def get_global_limits() -> dict[str, Any]:
    """读取平台级全局/每用户并发配置（单一真源为平台仓储）。"""
    from ....products.store import get_product_repository

    values = _default_global_values()
    records = await get_product_repository().list(SETTINGS_DOMAIN)
    record = next(
        (item for item in records if item.get("id") == SETTINGS_ID),
        None,
    )
    if record is not None:
        payload = _record_payload(record)
        values.update(
            {
                field: _parse_value(payload[field], field)
                for field in _ALLOWED_GLOBAL_FIELDS
                if field in payload
            }
        )
    return {
        **values,
        "configured": record is not None,
        "updated_at": (record or {}).get("updated_at"),
    }


async def _sync_global_runtime(values: dict[str, int]) -> bool:
    client = await _redis()
    if client is None:
        return False
    try:
        for field, value in values.items():
            await client.hset(GLOBAL_RUNTIME_KEY, field, value)
        return True
    except Exception:  # noqa: BLE001
        logger.warning(
            "concurrency_config: sync global limits failed", exc_info=True
        )
        return False


async def sync_global_runtime() -> bool:
    """启动期把平台级并发配置回填热层。"""
    limits = await get_global_limits()
    return await _sync_global_runtime(
        {
            field: limits[field]
            for field in _ALLOWED_GLOBAL_FIELDS
        }
    )


async def save_global_limits(
    payload: dict[str, Any], *, operator: str
) -> dict[str, Any]:
    """写平台级全局/每用户并发配置：真源 + 热层同步。"""
    from ....products.store import get_product_repository

    incoming = _validated_values(payload, _ALLOWED_GLOBAL_FIELDS)
    if not incoming:
        raise ValueError("至少提供一个并发配置项")
    current = await get_global_limits()
    values = {field: current[field] for field in _ALLOWED_GLOBAL_FIELDS}
    values.update(incoming)
    _validate_global_relation(values)
    capacity = values[FIELD_BUSINESS_POOL_MAX_ACTIVE_PODS]
    if capacity > 0:
        allocated = await _configured_business_pods()
        if allocated > capacity:
            raise ValueError(
                f"业务池容器总上限不能小于已分配数量（当前已分配 {allocated}）"
            )

    repo = get_product_repository()
    records = await repo.list(SETTINGS_DOMAIN)
    record = next(
        (item for item in records if item.get("id") == SETTINGS_ID),
        None,
    )
    data = {field: values[field] for field in _ALLOWED_GLOBAL_FIELDS}
    if record is None:
        record = {
            "id": SETTINGS_ID,
            "user_id": operator,
            **data,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
        }
        await repo.insert(SETTINGS_DOMAIN, record)
    else:
        updated = await repo.update(
            SETTINGS_DOMAIN,
            record["id"],
            {**data, "updated_at": _now_iso()},
        )
        record = updated or record

    synced = await _sync_global_runtime(data)
    _invalidate_all_pool_caches()
    return {
        **data,
        "configured": True,
        "updated_at": record.get("updated_at"),
        "runtime_synced": synced,
    }


def default_target_max_running() -> int:
    """未显式配置的目标并发默认值（平台配置，默认 1 路）。"""
    from ....config import PlatformSettings

    return PlatformSettings.from_env().chat_concurrency_limit


def global_max_active_pods() -> int:
    from ..workspace.workspace_k8s import K8sWorkspaceConfig

    return K8sWorkspaceConfig.from_env().max_active_pods


def business_pool_max_active_pods() -> int:
    from ....config import PlatformSettings

    return PlatformSettings.from_env().business_pool_max_active_pods


def platform_global_max_running() -> int:
    from ....config import PlatformSettings

    return PlatformSettings.from_env().chat_global_concurrency_limit


def platform_max_running_per_user() -> int:
    from ....config import PlatformSettings

    return PlatformSettings.from_env().chat_per_user_concurrency_limit


def debug_pool_max_running() -> int:
    """调试池对话并发上限：未发布智能体的开发调试共用。"""
    from ....config import PlatformSettings

    return PlatformSettings.from_env().debug_pool_max_running


def debug_pool_max_active_pods() -> int:
    """调试池容器上限：不随开发者创建的智能体数量增长。"""
    from ....config import PlatformSettings

    return PlatformSettings.from_env().debug_pool_max_active_pods


def _parse_value(value: Any, field: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} 必须为整数") from exc
    if parsed < 0:
        raise ValueError(f"{field} 不能为负数")
    return parsed


_ALLOWED_FIELDS = frozenset({FIELD_MAX_RUNNING, FIELD_MAX_ACTIVE_PODS})
_ALLOWED_GLOBAL_FIELDS = frozenset(
    {
        FIELD_GLOBAL_MAX_RUNNING,
        FIELD_MAX_RUNNING_PER_USER,
        FIELD_DEBUG_POOL_MAX_RUNNING,
        FIELD_DEBUG_POOL_MAX_ACTIVE_PODS,
        FIELD_BUSINESS_POOL_MAX_ACTIVE_PODS,
    }
)


def _validated_values(
    payload: dict[str, Any], allowed: frozenset[str]
) -> dict[str, int]:
    """校验调用方提供的字段集合（允许只给部分字段）。"""
    if not isinstance(payload, dict):
        raise ValueError("payload 必须是映射")
    unknown = set(payload) - allowed
    if unknown:
        raise ValueError(f"未知字段：{sorted(unknown)}")
    return {
        field: _parse_value(value, field)
        for field, value in payload.items()
    }


def _validated_fields(payload: dict[str, Any]) -> dict[str, int]:
    return _validated_values(payload, _ALLOWED_FIELDS)


def validate_target_concurrency(payload: Any) -> dict[str, int] | None:
    """校验发布档案携带的目标并发配置；空块返回 None 表示落默认。

    导入包与审批档案共用此入口，保证落库前整包拒绝、审批前字段校验口径一致。
    """
    if payload is None or payload == {}:
        return None
    return _validated_fields(payload)


def _normalized(payload: dict[str, Any] | None) -> dict[str, int]:
    """数据行 payload → 完整两维度视图，缺失字段回退全局默认。

    读取侧只取已知字段并校验其值，忽略历史行里可能混入的未知键；
    写入侧走 :func:`_validated_fields` 严格拒绝未知字段。
    """
    defaults = {
        FIELD_MAX_RUNNING: default_target_max_running(),
        FIELD_MAX_ACTIVE_PODS: global_max_active_pods(),
    }
    if payload is None:
        return defaults
    if not isinstance(payload, dict):
        raise ValueError("payload 必须是映射")
    return {
        **defaults,
        **{
            field: _parse_value(payload[field], field)
            for field in _ALLOWED_FIELDS
            if field in payload
        },
    }


def _record_payload(record: dict[str, Any]) -> dict[str, Any]:
    return record.get("payload") or {}


def _view(record: dict[str, Any], *, configured: bool = True) -> dict[str, Any]:
    values = _normalized(_record_payload(record))
    return {
        "target_type": record.get("target_type", TARGET_AGENT),
        "target_code": record.get("target_code", ""),
        **values,
        "configured": configured,
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
    }


async def _sync_hot_layers(
    target_type: str, target_code: str, values: dict[str, int]
) -> bool:
    """把两维度值写入 Redis 热层。返回是否成功（失败仅告警）。"""
    client = await _redis()
    if client is None:
        return False
    owner = owner_key(target_type, target_code)
    try:
        await client.hset(
            chat_concurrency_key(target_type, target_code),
            FIELD_MAX_RUNNING,
            values[FIELD_MAX_RUNNING],
        )
        await client.hset(
            pool_key(target_type, target_code),
            FIELD_MAX_ACTIVE_PODS,
            values[FIELD_MAX_ACTIVE_PODS],
        )
        logger.debug(
            "concurrency_config: hot layers synced (owner=%s)", owner
        )
        return True
    except Exception:  # noqa: BLE001
        logger.warning(
            "concurrency_config: sync hot layers failed (owner=%s)",
            owner,
            exc_info=True,
        )
        return False


async def _clear_hot_layers(target_type: str, target_code: str) -> bool:
    """删除两个热层键，使目标回退全局默认。"""
    client = await _redis()
    if client is None:
        return False
    owner = owner_key(target_type, target_code)
    try:
        await client.delete(
            chat_concurrency_key(target_type, target_code),
            pool_key(target_type, target_code),
        )
        return True
    except Exception:  # noqa: BLE001
        logger.warning(
            "concurrency_config: clear hot layers failed (owner=%s)",
            owner,
            exc_info=True,
        )
        return False


def _invalidate_manager_pool_cache(
    target_type: str, target_code: str
) -> None:
    """让 manager 的池大小进程内缓存立即失效。"""
    from ..workspace.workspace_k8s import get_k8s_manager

    manager = get_k8s_manager()
    invalidator = getattr(manager, "invalidate_pool_size", None)
    if invalidator is None:
        return
    owner = owner_key(target_type, target_code)
    try:
        invalidator(owner)
    except Exception:  # noqa: BLE001
        logger.warning(
            "concurrency_config: invalidate pool cache failed (owner=%s)",
            owner,
            exc_info=True,
        )


def _invalidate_all_pool_caches() -> None:
    """平台池相关设置变更后清空 manager 池大小缓存。"""
    from ..workspace.workspace_k8s import get_k8s_manager

    manager = get_k8s_manager()
    invalidator = getattr(manager, "invalidate_all_pool_sizes", None)
    if invalidator is None:
        return
    try:
        invalidator()
    except Exception:  # noqa: BLE001
        logger.warning(
            "concurrency_config: invalidate all pool caches failed",
            exc_info=True,
        )


async def _configured_business_pods(
    *, exclude: tuple[str, str] | None = None
) -> int:
    """已落库业务目标的沙箱池容器占用总和。"""
    from ....products.store import get_product_repository

    records = await get_product_repository().list(DOMAIN)
    total = 0
    for record in records:
        target_type = str(record.get("target_type") or TARGET_AGENT)
        target_code = str(record.get("target_code") or "").strip()
        if exclude and (target_type, target_code) == exclude:
            continue
        try:
            total += _normalized(_record_payload(record))[FIELD_MAX_ACTIVE_PODS]
        except ValueError:
            continue
    return total


async def check_business_capacity(
    target_type: str, target_code: str, max_active_pods: int
) -> None:
    """校验业务池总容器配额：已分配 + 本次申请不得超过上限（0 不限）。"""
    target_type, target_code = normalize_target(target_type, target_code)
    limits = await get_global_limits()
    capacity = int(limits.get(FIELD_BUSINESS_POOL_MAX_ACTIVE_PODS, 0) or 0)
    if capacity <= 0:
        return
    allocated = await _configured_business_pods(
        exclude=(target_type, target_code)
    )
    requested = int(max_active_pods or 0)
    if allocated + requested > capacity:
        raise ValueError(
            "业务池容器总上限为 "
            f"{capacity}，已分配 {allocated}，本次申请 {requested}，"
            "超出剩余容量"
        )


async def preview_concurrency(
    target_code: str,
    payload: dict[str, Any] | None,
    *,
    target_type: str = TARGET_AGENT,
) -> dict[str, int]:
    """计算保存后的完整并发视图（不写库），供审批前容量校验复用。"""
    target_type, target_code = normalize_target(target_type, target_code)
    incoming = _validated_fields(payload or {})
    from ....products.store import get_product_repository

    repo = get_product_repository()
    records = await repo.list(
        DOMAIN,
        filters={"target_type": target_type, "target_code": target_code},
    )
    merged = (
        _normalized(_record_payload(records[0]))
        if records
        else _normalized({})
    )
    merged.update(incoming)
    return merged


async def get_concurrency(
    target_code: str, *, target_type: str = TARGET_AGENT
) -> dict[str, Any]:
    """读取目标生效并发配置；未配置时返回全局默认视图。"""
    target_type, target_code = normalize_target(target_type, target_code)
    from ....products.store import get_product_repository

    repo = get_product_repository()
    records = await repo.list(
        DOMAIN,
        filters={"target_type": target_type, "target_code": target_code},
    )
    if records:
        return _view(records[0], configured=True)
    return {
        "target_type": target_type,
        "target_code": target_code,
        "max_running": default_target_max_running(),
        "max_active_pods": global_max_active_pods(),
        "configured": False,
        "created_at": None,
        "updated_at": None,
    }


async def list_concurrency() -> list[dict[str, Any]]:
    """列出全部目标的并发配置。"""
    from ....products.store import get_product_repository

    records = await get_product_repository().list(DOMAIN)
    return [_view(record, configured=True) for record in records]


async def save_concurrency(
    target_code: str,
    payload: dict[str, Any],
    *,
    operator: str,
    target_type: str = TARGET_AGENT,
) -> dict[str, Any]:
    """写并发配置：真源落库 + 两个热层同步 + manager 缓存失效。

    payload 只接受两维度的规范化字段；未知字段忽略，不塞进 payload。
    返回视图给路由层，``runtime_synced`` 反映热层是否同步成功。
    """
    target_type, target_code = normalize_target(target_type, target_code)
    incoming = _validated_fields(payload)
    from ....products.store import get_product_repository

    repo = get_product_repository()
    records = await repo.list(
        DOMAIN,
        filters={"target_type": target_type, "target_code": target_code},
    )
    # 部分更新：未提供的字段保留现有值，无现记录时才落全局默认。
    merged = (
        _normalized(_record_payload(records[0]))
        if records
        else _normalized({})
    )
    merged.update(incoming)
    values = merged
    await check_business_capacity(
        target_type, target_code, values[FIELD_MAX_ACTIVE_PODS]
    )
    data: dict[str, Any] = {
        FIELD_MAX_RUNNING: values[FIELD_MAX_RUNNING],
        FIELD_MAX_ACTIVE_PODS: values[FIELD_MAX_ACTIVE_PODS],
    }
    if records:
        updated = await repo.update(
            DOMAIN,
            records[0]["id"],
            {"payload": data},
        )
        record = updated or records[0]
    else:
        record = {
            "id": _new_id(),
            "user_id": operator,
            "target_type": target_type,
            "target_code": target_code,
            "payload": data,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
        }
        await repo.insert(DOMAIN, record)

    synced = await _sync_hot_layers(target_type, target_code, values)
    _invalidate_manager_pool_cache(target_type, target_code)
    return {
        "target_type": target_type,
        "target_code": target_code,
        **data,
        "configured": True,
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
        "runtime_synced": synced,
    }


def _new_id() -> str:
    from ....products.store import new_id

    return new_id()


def _now_iso() -> str:
    from ....products.store import now_iso

    return now_iso()


async def release_runtime(
    target_code: str, *, target_type: str = TARGET_AGENT
) -> None:
    """清除目标的两个并发热层与 manager 池大小缓存，不碰真源。

    供删除智能体/编排路径调用：真源行由平台记录清理统一删除，这里只
    回收运行时热层，避免重复打开业务仓储。Redis 失败只告警。
    """
    target_type, target_code = normalize_target(target_type, target_code)
    await _clear_hot_layers(target_type, target_code)
    _invalidate_manager_pool_cache(target_type, target_code)


async def delete_concurrency(
    target_code: str, *, target_type: str = TARGET_AGENT
) -> None:
    """删除并发配置：清真源 + 清两个热层 + manager 缓存失效。"""
    target_type, target_code = normalize_target(target_type, target_code)
    from ....products.store import get_product_repository

    repo = get_product_repository()
    for record in await repo.list(
        DOMAIN,
        filters={"target_type": target_type, "target_code": target_code},
    ):
        await repo.delete(DOMAIN, record["id"])
    await release_runtime(target_code, target_type=target_type)


async def sync_runtime() -> int:
    """启动期把真源全量回填到两个热层，返回回填条数。

    真源为空时不清热层——Redis 可能已有其他副本写入的配置，启动回填
    只做增量覆盖，不做全量清空。
    """
    from ....products.store import get_product_repository

    repo = get_product_repository()
    records = await repo.list(DOMAIN)
    count = 0
    for record in records:
        target_type = str(record.get("target_type") or TARGET_AGENT)
        target_code = str(record.get("target_code") or "").strip()
        if not target_code:
            continue
        try:
            normalized_type, code = normalize_target(target_type, target_code)
            values = _normalized(_record_payload(record))
        except ValueError:
            logger.warning(
                "concurrency_config: skip invalid record id=%s target=%s/%s",
                record.get("id"),
                target_type,
                target_code,
            )
            continue
        if await _sync_hot_layers(normalized_type, code, values):
            count += 1
    await sync_global_runtime()
    if count:
        logger.info("concurrency_config: runtime synced %d target(s)", count)
    return count


__all__ = [
    "DOMAIN",
    "SETTINGS_DOMAIN",
    "FIELD_MAX_RUNNING",
    "FIELD_MAX_ACTIVE_PODS",
    "FIELD_GLOBAL_MAX_RUNNING",
    "FIELD_MAX_RUNNING_PER_USER",
    "FIELD_DEBUG_POOL_MAX_RUNNING",
    "FIELD_DEBUG_POOL_MAX_ACTIVE_PODS",
    "FIELD_BUSINESS_POOL_MAX_ACTIVE_PODS",
    "TARGET_AGENT",
    "TARGET_ORCHESTRATION",
    "redis_client",
    "is_agent_approved",
    "platform_global_max_running",
    "platform_max_running_per_user",
    "runtime_global_limits",
    "get_global_limits",
    "save_global_limits",
    "sync_global_runtime",
    "default_target_max_running",
    "global_max_active_pods",
    "business_pool_max_active_pods",
    "check_business_capacity",
    "preview_concurrency",
    "get_concurrency",
    "list_concurrency",
    "save_concurrency",
    "release_runtime",
    "delete_concurrency",
    "sync_runtime",
]
