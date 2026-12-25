"""容器配额配置端口：单一真源 → 容器配额热层。

数据模型（并发上限 = 容器数）：

- 真源：平台 ``concurrency_limits`` 域，一条记录一个场景目标
  （``target_type`` = ``agent`` | ``orchestration``，``target_code`` 为
  ``agent_code`` 或编排 ``intent_type``），``payload`` 只有 ``containers``
  （该场景独占容器配额），未配置回退默认 1。
- 全局真源 ``concurrency_settings`` 单行：``debug_containers``（调试池配额）、
  ``per_user_sessions``（单用户单容器会话数上限，0=不限）。容器总上限
  ``max_containers`` 是服务启动时的物理容器数（``ADP_MAX_CONTAINERS``），
  只读，不从平台仓储读取，也不允许平台修改。
- 唯一容量约束：``debug_containers + Σ场景containers ≤ max_containers``。
- 热层：Redis Hash ``agentscope:pool:{owner}.containers`` 供容器配额闸门与
  workspace 池大小解析共用；全局字段写 ``agentscope:chat_concurrency:global``。

``owner`` 与键约定见 :mod:`.concurrency_target`：agent 保持裸 ``agent_code``，
编排为 ``orchestration:{intent_type}``，调试池为全局 ``debug``。该 owner 是
配额配置键（不含用户维度，审核员按目标配置）；容器物理槽位由 session-slot
池按索引稳定分配，配额调整只改逻辑归属、不重建容器。

写入路径集中在 :func:`save_concurrency` / :func:`delete_concurrency`：
先写真源，再尽力同步热层（Redis 异常不回滚真源、只记录状态），
并让 manager 缓存失效立即生效。启动期 :func:`sync_runtime` 把真源
全量回填到热层。读取侧（配额闸门 / manager）只读热层，不查真源。

本模块只依赖平台仓储与 SDK 共享 Redis 客户端，不改 SDK whl。
"""
from __future__ import annotations

import logging
from typing import Any

from .concurrency_target import (
    TARGET_AGENT,
    TARGET_ORCHESTRATION,
    normalize_target,
    owner_key,
    pool_key,
)

logger = logging.getLogger("bocomadp.concurrency_config")

DOMAIN = "concurrency_limits"
SETTINGS_DOMAIN = "concurrency_settings"
SETTINGS_ID = "platform"
# 场景级：一个场景 = 一个并发目标，containers 即该场景独占容器配额。
FIELD_CONTAINERS = "containers"
# 全局级：容器总上限 = 物理容器数；调试池配额；单用户单容器会话上限（0=不限）。
FIELD_MAX_CONTAINERS = "max_containers"
FIELD_DEBUG_CONTAINERS = "debug_containers"
FIELD_PER_USER_SESSIONS = "per_user_sessions"
DEBUG_OWNER = "debug"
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
        FIELD_MAX_CONTAINERS: max_containers(),
        FIELD_DEBUG_CONTAINERS: debug_containers(),
        FIELD_PER_USER_SESSIONS: per_user_sessions(),
    }


def _validate_global_relation(values: dict[str, int]) -> None:
    """调试配额不得超过容器总数；per_user 为独立的对话防刷维度。"""
    total = values[FIELD_MAX_CONTAINERS]
    debug = values[FIELD_DEBUG_CONTAINERS]
    if total <= 0:
        raise ValueError("容器总上限必须为正整数")
    if debug > total:
        raise ValueError("调试池容器配额不能大于容器总上限")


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
    """读取平台级并发配置：容器总上限取启动配置，其余取平台仓储真源。"""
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
                for field in _WRITABLE_GLOBAL_FIELDS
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
    """写平台级可编辑并发配置（调试池配额/单容器会话上限）。

    容器总上限是服务启动时的物理容器数（``ADP_MAX_CONTAINERS``），
    不接受平台修改，请求携带该字段直接拒绝。
    """
    from ....products.store import get_product_repository

    if FIELD_MAX_CONTAINERS in payload:
        raise ValueError(
            "容器总上限是服务启动时的物理容器数，不可通过平台修改"
        )
    incoming = _validated_values(payload, _WRITABLE_GLOBAL_FIELDS)
    if not incoming:
        raise ValueError("至少提供一个并发配置项")
    current = await get_global_limits()
    values = {field: current[field] for field in _ALLOWED_GLOBAL_FIELDS}
    values.update(incoming)
    _validate_global_relation(values)
    # 调大调试配额时，不能超过容器总上限中已分配场景之外的剩余容量。
    allocated = await configured_scene_containers()
    required = values[FIELD_DEBUG_CONTAINERS] + allocated
    if required > values[FIELD_MAX_CONTAINERS]:
        raise ValueError(
            f"调试配额与已分配场景配额之和超过容器总上限"
            f"（容器总上限 {values[FIELD_MAX_CONTAINERS]}，"
            f"当前至少需要 {required}）"
        )

    repo = get_product_repository()
    records = await repo.list(SETTINGS_DOMAIN)
    record = next(
        (item for item in records if item.get("id") == SETTINGS_ID),
        None,
    )
    data = {field: values[field] for field in _WRITABLE_GLOBAL_FIELDS}
    if record is None:
        record = {
            "id": SETTINGS_ID,
            "user_id": operator,
            "payload": data,
            "created_at": _now_iso(),
            "updated_at": _now_iso(),
        }
        await repo.insert(SETTINGS_DOMAIN, record)
    else:
        updated = await repo.update(
            SETTINGS_DOMAIN,
            record["id"],
            {"payload": data, "updated_at": _now_iso()},
        )
        record = updated or record

    synced = await _sync_global_runtime(values)
    _invalidate_all_pool_caches()
    return {
        **values,
        "configured": True,
        "updated_at": record.get("updated_at"),
        "runtime_synced": synced,
    }


def default_scene_containers() -> int:
    """未显式配置场景的默认容器配额（1 个）。"""
    return 1


def max_containers() -> int:
    """全局容器总上限 = 物理容器数，启动全预热。"""
    from ....config import PlatformSettings

    return PlatformSettings.from_env().max_containers


def debug_containers() -> int:
    """调试池容器配额：所有未发布智能体的调试会话共享。"""
    from ....config import PlatformSettings

    return PlatformSettings.from_env().debug_containers


def per_user_sessions() -> int:
    """单用户单目标（单容器）会话数上限（0=不限），与容器配额正交。"""
    from ....config import PlatformSettings

    return PlatformSettings.from_env().per_user_sessions


async def session_limit_per_container() -> int:
    """读取单用户单容器会话数上限（运行时热层优先，回退配置默认）。"""
    limits = await runtime_global_limits()
    return int(limits.get(FIELD_PER_USER_SESSIONS, 0))


async def scene_containers(owner: str) -> int:
    """读取 owner 的容器配额：调试池读运行时全局配额，业务场景读池热层。

    供容器配额闸门在会话激活时读取，与 workspace 池大小解析同一口径。
    调试池配额是运行时可变项，必须读全局热层（与闸机的用户级配置同源），
    不能读环境变量默认值，否则页面调整调试用途配额不会生效。
    """
    from .concurrency_target import DEBUG_OWNER

    if str(owner or "").strip() == DEBUG_OWNER:
        limits = await runtime_global_limits()
        return int(limits[FIELD_DEBUG_CONTAINERS])
    # 场景配额真源即 containers；热层未同步时回退默认。
    client = await _redis()
    if client is not None:
        try:
            raw = await client.hget(
                f"agentscope:pool:{owner}", FIELD_CONTAINERS
            )
            if raw is not None:
                return _parse_value(raw, FIELD_CONTAINERS)
        except Exception:  # noqa: BLE001 - 热层异常回退真源/默认
            logger.warning(
                "concurrency_config: read scene containers failed (owner=%s)",
                owner, exc_info=True,
            )
    return default_scene_containers()


def _parse_value(value: Any, field: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} 必须为整数") from exc
    if parsed < 0:
        raise ValueError(f"{field} 不能为负数")
    return parsed


_ALLOWED_FIELDS = frozenset({FIELD_CONTAINERS})
_ALLOWED_GLOBAL_FIELDS = frozenset(
    {
        FIELD_MAX_CONTAINERS,
        FIELD_DEBUG_CONTAINERS,
        FIELD_PER_USER_SESSIONS,
    }
)
# 容器总上限来自启动时的物理容器数，只读；平台可写的仅调试配额与单用户上限。
_WRITABLE_GLOBAL_FIELDS = frozenset(
    {
        FIELD_DEBUG_CONTAINERS,
        FIELD_PER_USER_SESSIONS,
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
    """数据行 payload → 场景容器配额视图，缺失字段回退默认。

    读取侧只认 ``containers``；旧字段由启动期一次性迁移转换，读取侧不做
    兼容兜底。写入侧走 :func:`_validated_fields` 严格拒绝未知字段。
    """
    defaults = {FIELD_CONTAINERS: default_scene_containers()}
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
        "scene_code": record.get("scene_code", ""),
        **values,
        "configured": configured,
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
    }


async def _sync_hot_layers(
    target_type: str, target_code: str, values: dict[str, int]
) -> bool:
    """把场景容器配额写入 Redis 热层。返回是否成功（失败仅告警）。

    场景并发上限就是容器数，只有一处热层：``agentscope:pool:{owner}.containers``，
    供容器配额闸门与 workspace 池大小解析共用，杜绝两处口径漂移。
    """
    client = await _redis()
    if client is None:
        return False
    owner = owner_key(target_type, target_code)
    try:
        await client.hset(
            pool_key(target_type, target_code),
            FIELD_CONTAINERS,
            values[FIELD_CONTAINERS],
        )
        logger.debug(
            "concurrency_config: pool containers synced (owner=%s)", owner
        )
        return True
    except Exception:  # noqa: BLE001
        logger.warning(
            "concurrency_config: sync pool containers failed (owner=%s)",
            owner,
            exc_info=True,
        )
        return False


async def _clear_hot_layers(target_type: str, target_code: str) -> bool:
    """删除场景池热层键，使目标回退默认容器配额。"""
    client = await _redis()
    if client is None:
        return False
    owner = owner_key(target_type, target_code)
    try:
        await client.delete(pool_key(target_type, target_code))
        return True
    except Exception:  # noqa: BLE001
        logger.warning(
            "concurrency_config: clear pool containers failed (owner=%s)",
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


async def configured_scene_containers(
    *, exclude: tuple[str, str] | None = None
) -> int:
    """已分配的场景容器配额总和（调试池不在此列）。"""
    from ....products.store import get_product_repository

    records = await get_product_repository().list(DOMAIN)
    total = 0
    for record in records:
        target_type = str(record.get("target_type") or TARGET_AGENT)
        target_code = str(record.get("target_code") or "").strip()
        if exclude and (target_type, target_code) == exclude:
            continue
        try:
            total += _normalized(_record_payload(record))[FIELD_CONTAINERS]
        except ValueError:
            continue
    return total


async def check_container_budget(
    target_type: str, target_code: str, containers: int
) -> None:
    """校验容器预算：调试配额 + Σ场景配额 + 本次申请 ≤ 总上限。

    新增场景只能使用空闲配额，不能抢占其他场景；要扩容须先调小其他场景。
    """
    target_type, target_code = normalize_target(target_type, target_code)
    limits = await get_global_limits()
    total = int(limits.get(FIELD_MAX_CONTAINERS, 0) or 0)
    debug = int(limits.get(FIELD_DEBUG_CONTAINERS, 0) or 0)
    allocated = await configured_scene_containers(
        exclude=(target_type, target_code)
    )
    requested = int(containers or 0)
    if debug + allocated + requested > total:
        raise ValueError(
            f"容器总上限为 {total}，调试池占用 {debug}，已分配场景 {allocated}，"
            f"本次申请 {requested}，超出剩余容量；"
            "请先调小其他场景配额"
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
        "scene_code": "",
        FIELD_CONTAINERS: default_scene_containers(),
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
    scene_code: str = "",
) -> dict[str, Any]:
    """写场景容器配额：真源落库 + 池热层同步 + manager 缓存失效。

    payload 只接受 ``containers``；未知字段拒绝，不塞进 payload。
    ``scene_code`` 是归属维度，落在独立列，不进 payload。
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
    # 部分更新：未提供的字段保留现有值，无现记录时才落默认配额。
    merged = (
        _normalized(_record_payload(records[0]))
        if records
        else _normalized({})
    )
    merged.update(incoming)
    values = merged
    await check_container_budget(
        target_type, target_code, values[FIELD_CONTAINERS]
    )
    data: dict[str, Any] = {
        FIELD_CONTAINERS: values[FIELD_CONTAINERS],
    }
    # 归属维度：显式传入的场景码优先；否则保留已有值，兼容存量配置。
    existing_scene = str(records[0].get("scene_code") or "") if records else ""
    effective_scene = scene_code or existing_scene
    if records:
        updated = await repo.update(
            DOMAIN,
            records[0]["id"],
            {"payload": data, "scene_code": effective_scene},
        )
        record = updated or records[0]
    else:
        record = {
            "id": _new_id(),
            "user_id": operator,
            "target_type": target_type,
            "target_code": target_code,
            "scene_code": effective_scene,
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
        "scene_code": effective_scene,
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
    "FIELD_CONTAINERS",
    "FIELD_MAX_CONTAINERS",
    "FIELD_DEBUG_CONTAINERS",
    "FIELD_PER_USER_SESSIONS",
    "DEBUG_OWNER",
    "TARGET_AGENT",
    "TARGET_ORCHESTRATION",
    "redis_client",
    "is_agent_approved",
    "runtime_global_limits",
    "get_global_limits",
    "save_global_limits",
    "sync_global_runtime",
    "default_scene_containers",
    "max_containers",
    "debug_containers",
    "per_user_sessions",
    "scene_containers",
    "configured_scene_containers",
    "check_container_budget",
    "preview_concurrency",
    "get_concurrency",
    "list_concurrency",
    "save_concurrency",
    "release_runtime",
    "delete_concurrency",
    "sync_runtime",
]
