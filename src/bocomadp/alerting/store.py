"""告警事件状态存储（平台仓储 ``alert_events`` 域）。

一条记录 = 一个指纹（``rule_id:scope``）的一次生命周期：

- ``status``：``active`` → ``resolved``（历史数据可能保留 ``acked`` / ``muted``）；
- 重复命中只更新"最近命中时间 / 当前值"，不新建记录；
- 历史与活跃同表，接口按 ``status`` 过滤，避免两套存储口径漂移。

DB 不可用时退化为进程内字典（接口仍可读，只是重启即失忆）。
"""

from __future__ import annotations

import logging
from typing import Any

from ..products.store import get_product_repository, new_id, now_iso
from .agents import agent_code_of
from .config import AlertingSettings

logger = logging.getLogger("bocomadp.alerting.store")

DOMAIN = "alert_events"

STATUS_ACTIVE = "active"
STATUS_ACKED = "acked"
STATUS_MUTED = "muted"
STATUS_RESOLVED = "resolved"
OPEN_STATUSES = frozenset({STATUS_ACTIVE, STATUS_ACKED, STATUS_MUTED})

_FALLBACK: dict[str, dict[str, Any]] = {}


def fingerprint(rule_id: str, scope: str) -> str:
    return f"{rule_id}:{scope or 'global'}"


def _payload(record: dict[str, Any]) -> dict[str, Any]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


def _view(record: dict[str, Any]) -> dict[str, Any]:
    data = {**_payload(record)}
    data.setdefault("id", record.get("id", ""))
    data.setdefault("created_at", record.get("created_at"))
    data.setdefault("updated_at", record.get("updated_at"))
    return data


async def _flush_fallback() -> dict[str, dict[str, Any]]:
    """DB 恢复后把降级记录回灌；返回仍未能回灌的记录（按 id 索引）。"""
    pending: dict[str, dict[str, Any]] = {}
    if not _FALLBACK:
        return pending
    repository = get_product_repository()
    for record_id, view in list(_FALLBACK.items()):
        try:
            existing = await repository.get(DOMAIN, record_id)
            if existing is None:
                await repository.insert(
                    DOMAIN,
                    {
                        "id": record_id,
                        "user_id": str(view.get("operator") or "platform"),
                        "payload": view,
                        "created_at": view.get("created_at", now_iso()),
                        "updated_at": view.get("updated_at", now_iso()),
                    },
                )
            else:
                await repository.update(
                    DOMAIN,
                    record_id,
                    {"payload": view, "updated_at": view.get("updated_at", now_iso())},
                )
            _FALLBACK.pop(record_id, None)
        except Exception:  # noqa: BLE001 - 仍不可用则保留在降级存储中
            pending[record_id] = view
    return pending


async def _list_all() -> list[dict[str, Any]]:
    try:
        # 先回灌再读列表，确保刚恢复的记录出现在本次结果中；未回灌的继续合并。
        pending = await _flush_fallback()
        records = await get_product_repository().list(DOMAIN)
    except Exception:  # noqa: BLE001 - DB 不可用退化为进程内
        logger.warning("alerting store: list failed, use fallback", exc_info=True)
        return [dict(item) for item in _FALLBACK.values()]
    merged = {str(item.get("id")): item for item in (_view(r) for r in records)}
    merged.update(pending)
    return list(merged.values())


async def list_active() -> list[dict[str, Any]]:
    items = [item for item in await _list_all() if item.get("status") in OPEN_STATUSES]
    items.sort(key=lambda item: str(item.get("last_seen_at") or ""), reverse=True)
    return items


async def list_history(
    *,
    limit: int = 50,
    offset: int = 0,
    status: str = "",
    metric: str = "",
    scope: str = "",
    rule_id: str = "",
    severity: str = "",
    fingerprint: str = "",
    agent_code: str = "",
    agent_name: str = "",
) -> dict[str, Any]:
    """按任意维度组合过滤历史与活跃告警，过滤后排序再分页。

    ``metric`` / ``status`` / ``rule_id`` / ``severity`` / ``fingerprint`` /
    ``agent_code`` 为精确匹配，``scope`` / ``agent_name`` 为子串匹配
    （大小写不敏感）；空字符串忽略该条件。
    ``total`` 为过滤后的总数（非全表总数）。
    """
    items = await _list_all()
    if status:
        items = [item for item in items if item.get("status") == status]
    if metric:
        items = [item for item in items if item.get("metric") == metric]
    if scope:
        needle = scope.strip().lower()
        items = [
            item for item in items
            if needle in str(item.get("scope") or "").lower()
        ]
    if rule_id:
        items = [item for item in items if item.get("rule_id") == rule_id]
    if severity:
        items = [item for item in items if item.get("severity") == severity]
    if fingerprint:
        items = [item for item in items if item.get("fingerprint") == fingerprint]
    if agent_code:
        code = agent_code.strip()
        items = [
            item for item in items
            if str(item.get("agent_code") or "") == code
        ]
    if agent_name:
        needle = agent_name.strip().lower()
        items = [
            item for item in items
            if needle in str(item.get("agent_name") or "").lower()
        ]
    items.sort(key=lambda item: str(item.get("last_seen_at") or ""), reverse=True)
    total = len(items)
    return {"items": items[offset:offset + limit], "total": total}


async def find_open(fp: str) -> dict[str, Any] | None:
    for item in await _list_all():
        if item.get("fingerprint") == fp and item.get("status") in OPEN_STATUSES:
            return item
    return None


async def _persist(view: dict[str, Any]) -> dict[str, Any]:
    record_id = str(view.get("id") or new_id())
    view["id"] = record_id
    view["updated_at"] = now_iso()
    view.setdefault("created_at", view["updated_at"])
    try:
        repository = get_product_repository()
        existing = await repository.get(DOMAIN, record_id)
        if existing is None:
            await repository.insert(
                DOMAIN,
                {
                    "id": record_id,
                    "user_id": str(view.get("operator") or "platform"),
                    "payload": view,
                    "created_at": view["created_at"],
                    "updated_at": view["updated_at"],
                },
            )
        else:
            await repository.update(
                DOMAIN,
                record_id,
                {
                    "payload": view,
                    "user_id": str(view.get("operator") or "platform"),
                    "updated_at": view["updated_at"],
                },
            )
    except Exception:  # noqa: BLE001 - 落库失败退化为进程内
        logger.warning("alerting store: persist failed", exc_info=True)
        _FALLBACK[record_id] = dict(view)
    return view


async def open_or_update(
    fp: str,
    *,
    rule: dict[str, Any],
    scope: str,
    value: float | None,
    message: str,
    agent_code: str | None = None,
    agent_name: str = "",
    detail: dict[str, Any] | None = None,
    notify: bool = False,
) -> dict[str, Any]:
    """命中时创建或更新活跃告警（重复命中只刷新最近值）。

    ``notify=True`` 时在同一次落库中写入 ``notified_at``，避免评估链路额外
    全表扫描与二次写库；``notify=False`` 保留原有 ``notified_at`` 供冷却判断。

    ``agent_code`` 缺省从 ``scope`` 推导；``agent_name`` 由评估器 best-effort
    解析后传入，空值不覆盖已有名称（保留历史快照）。
    """
    now = now_iso()
    existing = await find_open(fp)
    view: dict[str, Any] = dict(existing) if existing else {}
    resolved_code = (
        agent_code if agent_code is not None else agent_code_of(scope)
    )
    view.pop("occurrences", None)
    view.update(
        {
            "fingerprint": fp,
            "rule_id": rule.get("rule_id"),
            "rule_name": rule.get("name"),
            "metric": rule.get("metric"),
            "scope": scope,
            "agent_code": resolved_code or view.get("agent_code") or "",
            "agent_name": str(agent_name or "") or view.get("agent_name") or "",
            "severity": rule.get("severity"),
            "status": view.get("status") or STATUS_ACTIVE,
            "value": value,
            "threshold": rule.get("threshold"),
            "op": rule.get("op"),
            "message": message,
            "detail": detail or {},
            "last_seen_at": now,
        }
    )
    view.setdefault("first_seen_at", now)
    view.setdefault("acked_by", None)
    view.setdefault("muted_until", None)
    if notify:
        view["notified_at"] = now
    else:
        view.setdefault("notified_at", None)
    return await _persist(view)


async def resolve(fp: str, *, message: str = "") -> dict[str, Any] | None:
    """恢复：标记 resolved（保留记录供历史查询）。"""
    existing = await find_open(fp)
    if existing is None:
        return None
    view = dict(existing)
    view["status"] = STATUS_RESOLVED
    view["resolved_at"] = now_iso()
    if message:
        view["message"] = message
    return await _persist(view)


async def prune() -> int:
    """按 ``history_limit`` 裁剪已恢复的历史记录，返回删除条数。"""
    limit = AlertingSettings.from_env().history_limit
    items = await _list_all()
    resolved = [
        item for item in items if item.get("status") == STATUS_RESOLVED
    ]
    if len(resolved) <= limit:
        return 0
    resolved.sort(key=lambda item: str(item.get("resolved_at") or ""))
    surplus = resolved[: len(resolved) - limit]
    removed = 0
    try:
        repository = get_product_repository()
        for item in surplus:
            if await repository.delete(DOMAIN, str(item.get("id"))):
                removed += 1
    except Exception:  # noqa: BLE001
        logger.warning("alerting store: prune failed", exc_info=True)
        return 0
    for item in surplus:
        _FALLBACK.pop(str(item.get("id")), None)
    return removed


def reset_fallback() -> None:
    """测试用：清空进程内降级存储。"""
    _FALLBACK.clear()


__all__ = [
    "DOMAIN",
    "OPEN_STATUSES",
    "STATUS_ACKED",
    "STATUS_ACTIVE",
    "STATUS_MUTED",
    "STATUS_RESOLVED",
    "find_open",
    "fingerprint",
    "list_active",
    "list_history",
    "open_or_update",
    "prune",
    "reset_fallback",
    "resolve",
]
