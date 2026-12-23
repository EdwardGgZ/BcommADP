"""槽位账本：内存与 Redis 多副本实现。

槽位池的调度状态（槽位状态、owner/user/sessions、last_active、槽位锁、会话
恢复元数据）统一经本模块读写。纯状态转移函数集中在模块前半部分，内存账本与
Redis 账本共用同一套语义；Redis 实现使用 WATCH/MULTI 乐观事务，保证多副本
下槽位占用、配额计数与归还/回收互斥。
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable


class SlotState(str, Enum):
    IDLE = "idle"
    BUSY = "busy"
    DEGRADED = "degraded"


class SlotCapacityError(RuntimeError):
    """无可用槽位（全部占用、锁定或 DEGRADED）。"""


@dataclass
class Slot:
    index: int
    state: SlotState = SlotState.IDLE
    # 配额分组键（业务场景 owner 或全局 debug），粘滞与配额计数都按它分组。
    owner: str = ""
    owner_user: str = ""
    # session_id -> agent，粘滞期内同用户的多个会话可属不同目标，
    # 归档键需要各自的 agent，故按会话记录而非按槽位记录。
    sessions: dict[str, str] = field(default_factory=dict)
    last_active: float = 0.0
    # 槽位操作锁（归还/回收/重建）：带 token 的短期租约，不跨副本共享锁对象。
    lock: str = ""
    lock_expires: float = 0.0
    # 槽位复用世代：每次重新分配给新会话/归还复位后递增，供跨副本缓存校验。
    generation: int = 0


@dataclass
class AcquireOutcome:
    """账本 acquire 结果：ok / quota / capacity / need_reclaim / need_rebuild。"""

    status: str
    slot: Slot | None = None
    message: str = ""


#: 槽位操作锁默认租约（秒），需覆盖大工作区 stage-out 与清空耗时。
DEFAULT_LOCK_TTL = 1800.0


def _new_token() -> str:
    return uuid.uuid4().hex


def _clone_slot(slot: Slot) -> Slot:
    return Slot(
        index=slot.index,
        state=slot.state,
        owner=slot.owner,
        owner_user=slot.owner_user,
        sessions=dict(slot.sessions),
        last_active=slot.last_active,
        lock=slot.lock,
        lock_expires=slot.lock_expires,
        generation=slot.generation,
    )


def _lock_active(slot: Slot, now: float) -> bool:
    return bool(slot.lock) and slot.lock_expires > now


def _expire_lock(slot: Slot, now: float) -> None:
    if slot.lock and slot.lock_expires <= now:
        slot.lock = ""
        slot.lock_expires = 0.0


def _clear_lock(slot: Slot) -> None:
    slot.lock = ""
    slot.lock_expires = 0.0


def slot_to_json(slot: Slot) -> str:
    return json.dumps(
        {
            "state": slot.state.value,
            "owner": slot.owner,
            "owner_user": slot.owner_user,
            "sessions": slot.sessions,
            "last_active": slot.last_active,
            "lock": slot.lock,
            "lock_expires": slot.lock_expires,
            "generation": int(slot.generation),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def slot_from_json(index: int, raw: str) -> Slot:
    data = json.loads(raw) if raw else {}
    try:
        state = SlotState(str(data.get("state", SlotState.IDLE.value)))
    except ValueError:
        state = SlotState.DEGRADED
    sessions_raw = data.get("sessions") or {}
    sessions = {
        str(k): str(v) for k, v in sessions_raw.items()
    } if isinstance(sessions_raw, dict) else {}
    return Slot(
        index=index,
        state=state,
        owner=str(data.get("owner", "")),
        owner_user=str(data.get("owner_user", "")),
        sessions=sessions,
        last_active=float(data.get("last_active", 0.0) or 0.0),
        lock=str(data.get("lock", "")),
        lock_expires=float(data.get("lock_expires", 0.0) or 0.0),
        generation=int(data.get("generation", 0) or 0),
    )


def meta_to_json(meta: dict[str, Any]) -> str:
    return json.dumps(
        {
            "slot": int(meta.get("slot", -1)),
            "owner": str(meta.get("owner", "")),
            "agent": str(meta.get("agent", "")),
            "user": str(meta.get("user", "")),
            "workspace_id": str(meta.get("workspace_id", "")),
            "generation": int(meta.get("generation", 0) or 0),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def meta_from_json(raw: str) -> dict[str, Any]:
    data = json.loads(raw) if raw else {}
    return {
        "slot": int(data.get("slot", -1)),
        "owner": str(data.get("owner", "")),
        "agent": str(data.get("agent", "")),
        "user": str(data.get("user", "")),
        "workspace_id": str(data.get("workspace_id", "")),
        "generation": int(data.get("generation", 0) or 0),
    }


def _session_meta(
    slot: Slot,
    *,
    owner: str,
    agent: str,
    user: str,
    workspace_id: str,
) -> dict[str, Any]:
    return {
        "slot": slot.index,
        "owner": owner,
        "agent": agent,
        "user": user,
        "workspace_id": workspace_id,
        "generation": slot.generation,
    }


def find_session_slot(
    slots: list[Slot], sessions: dict[str, dict[str, Any]], session: str
) -> Slot | None:
    meta = sessions.get(session)
    if not meta:
        return None
    try:
        index = int(meta.get("slot", -1))
    except (TypeError, ValueError):
        return None
    if not 0 <= index < len(slots):
        return None
    slot = slots[index]
    if slot.state == SlotState.BUSY and session in slot.sessions:
        return slot
    return None


def apply_acquire(
    slots: list[Slot],
    sessions: dict[str, dict[str, Any]],
    *,
    owner: str,
    agent: str,
    user: str,
    session: str,
    workspace_id: str,
    quota: int,
    sticky_ttl: float,
    now: float,
    session_limit: int = 0,
) -> AcquireOutcome:
    """执行一次原子 acquire 状态转移（调用方负责持久化）。

    ``session_limit`` 是同一用户在同一容器内的会话数上限（0=不限）；粘滞
    槽位达到上限后不再复用，继续走配额闸门占用新的空闲容器，使同用户同
    智能体的第 N+1 个会话分配到另一个容器而非被拒绝。
    """
    # 1) 已绑定会话：直接命中，避免跨副本重复占槽
    meta = sessions.get(session)
    if meta:
        slot = find_session_slot(slots, sessions, session)
        if slot is not None:
            _expire_lock(slot, now)
            if _lock_active(slot, now):
                return AcquireOutcome(
                    "capacity", message="槽位正在归还或回收，请稍后重试"
                )
            slot.last_active = now
            sessions[session] = _session_meta(
                slot,
                owner=meta.get("owner") or slot.owner,
                agent=agent or meta.get("agent", ""),
                user=user or meta.get("user", ""),
                workspace_id=workspace_id or meta.get("workspace_id", ""),
            )
            return AcquireOutcome("ok", slot=slot)
        try:
            bound_index = int(meta.get("slot", -1))
        except (TypeError, ValueError):
            bound_index = -1
        if (
            0 <= bound_index < len(slots)
            and slots[bound_index].state == SlotState.DEGRADED
        ):
            # DEGRADED 槽位保留会话以做 rebuild 清理；期间不得把同一会话
            # 改绑其他槽位，否则旧槽位清理会误伤新绑定。
            return AcquireOutcome(
                "need_rebuild",
                slot=slots[bound_index],
                message="会话所在槽位已降级，等待重建",
            )
        sessions.pop(session, None)

    # 2) 粘滞命中：同 owner + 同 user 仍持有、未超时且容器内会话未达上限
    for slot in slots:
        _expire_lock(slot, now)
        if (
            slot.state == SlotState.BUSY
            and not slot.lock
            and slot.owner == owner
            and slot.owner_user == user
            and now - slot.last_active <= sticky_ttl
            and (session_limit <= 0 or len(slot.sessions) < session_limit)
        ):
            slot.sessions[session] = agent
            slot.last_active = now
            sessions[session] = _session_meta(
                slot,
                owner=owner,
                agent=agent,
                user=user,
                workspace_id=workspace_id,
            )
            return AcquireOutcome("ok", slot=slot)

    # 3) 配额闸门：该 owner 已占容器数达到配额则拒绝
    if quota > 0:
        used = sum(
            1
            for slot in slots
            if slot.state == SlotState.BUSY and slot.owner == owner
        )
        if used >= quota:
            return AcquireOutcome(
                "quota",
                message=f"场景 {owner} 的容器配额已用尽（上限 {quota}）",
            )

    # 4) 空闲槽位
    for slot in slots:
        _expire_lock(slot, now)
        if slot.state == SlotState.IDLE and not slot.lock:
            slot.generation += 1
            slot.state = SlotState.BUSY
            slot.owner = owner
            slot.owner_user = user
            slot.sessions = {session: agent}
            slot.last_active = now
            _clear_lock(slot)
            sessions[session] = _session_meta(
                slot,
                owner=owner,
                agent=agent,
                user=user,
                workspace_id=workspace_id,
            )
            return AcquireOutcome("ok", slot=slot)

    # 5) 存在超时槽位：交给 SlotPool 领锁执行归档清空后再重试
    for slot in slots:
        _expire_lock(slot, now)
        if (
            slot.state == SlotState.BUSY
            and not slot.lock
            and now - slot.last_active > sticky_ttl
        ):
            return AcquireOutcome("need_reclaim")

    return AcquireOutcome("capacity", message="无可用槽位（全部占用或损坏）")


def apply_claim_stale(
    slots: list[Slot],
    *,
    token: str,
    sticky_ttl: float,
    lock_ttl: float,
    now: float,
) -> Slot | None:
    """领取一个超时槽位的操作锁并返回快照。"""
    for slot in slots:
        _expire_lock(slot, now)
        if (
            slot.state == SlotState.BUSY
            and not slot.lock
            and now - slot.last_active > sticky_ttl
        ):
            slot.lock = token
            slot.lock_expires = now + lock_ttl
            return _clone_slot(slot)
    return None


def apply_finish_reclaim(
    slots: list[Slot],
    sessions: dict[str, dict[str, Any]],
    *,
    index: int,
    token: str,
    success: bool,
) -> bool:
    if not 0 <= index < len(slots):
        return False
    slot = slots[index]
    if slot.lock != token:
        return False
    session_ids = list(slot.sessions)
    if success:
        slot.state = SlotState.IDLE
        slot.owner = ""
        slot.owner_user = ""
        slot.sessions = {}
        slot.last_active = 0.0
        slot.generation += 1
        for sid in session_ids:
            sessions.pop(sid, None)
    else:
        # 保留 sessions/元数据，交由 rebuild 按后端通道逐个清理残留目录
        slot.state = SlotState.DEGRADED
    _clear_lock(slot)
    return True


def apply_claim_session_release(
    slots: list[Slot],
    sessions: dict[str, dict[str, Any]],
    *,
    session: str,
    token: str,
    lock_ttl: float,
    now: float,
) -> Slot | None:
    meta = sessions.get(session)
    if not meta:
        return None
    try:
        index = int(meta.get("slot", -1))
    except (TypeError, ValueError):
        return None
    if not 0 <= index < len(slots):
        sessions.pop(session, None)
        return None
    slot = slots[index]
    _expire_lock(slot, now)
    if slot.lock:
        return None
    if slot.state == SlotState.DEGRADED:
        # 降级槽位保留会话元数据，rebuild 成功时统一清理。
        return None
    if slot.state != SlotState.BUSY or session not in slot.sessions:
        sessions.pop(session, None)
        return None
    slot.lock = token
    slot.lock_expires = now + lock_ttl
    return _clone_slot(slot)


def apply_finish_session_release(
    slots: list[Slot],
    sessions: dict[str, dict[str, Any]],
    *,
    session: str,
    index: int,
    token: str,
    success: bool,
    now: float,
) -> bool:
    if not 0 <= index < len(slots):
        return False
    slot = slots[index]
    if slot.lock != token:
        return False
    if success:
        slot.sessions.pop(session, None)
        sessions.pop(session, None)
        if not slot.sessions:
            slot.state = SlotState.IDLE
            slot.owner = ""
            slot.owner_user = ""
            slot.last_active = 0.0
            slot.generation += 1
        else:
            slot.last_active = now
    else:
        # 保留其余会话与元数据，rebuild 时统一清理
        slot.state = SlotState.DEGRADED
    _clear_lock(slot)
    return True


def apply_claim_rebuild(
    slots: list[Slot],
    *,
    index: int,
    token: str,
    lock_ttl: float,
    now: float,
) -> Slot | None:
    if not 0 <= index < len(slots):
        return None
    slot = slots[index]
    _expire_lock(slot, now)
    if slot.state != SlotState.DEGRADED or slot.lock:
        return None
    slot.lock = token
    slot.lock_expires = now + lock_ttl
    return _clone_slot(slot)


def apply_finish_rebuild(
    slots: list[Slot],
    sessions: dict[str, dict[str, Any]],
    *,
    index: int,
    token: str,
    success: bool,
) -> bool:
    if not 0 <= index < len(slots):
        return False
    slot = slots[index]
    if slot.lock != token:
        return False
    if success:
        for sid in list(slot.sessions):
            meta = sessions.get(sid)
            if meta is None:
                continue
            try:
                bound_index = int(meta.get("slot", -1))
            except (TypeError, ValueError):
                continue
            if bound_index == index:
                sessions.pop(sid, None)
        slot.state = SlotState.IDLE
        slot.owner = ""
        slot.owner_user = ""
        slot.sessions = {}
        slot.last_active = 0.0
        slot.generation += 1
    _clear_lock(slot)
    return True


def apply_touch(
    slots: list[Slot],
    sessions: dict[str, dict[str, Any]],
    *,
    session: str,
    now: float,
) -> bool:
    slot = find_session_slot(slots, sessions, session)
    if slot is None:
        return False
    if _lock_active(slot, now):
        return False
    slot.last_active = now
    return True


def apply_renew_operation_lock(
    slots: list[Slot],
    *,
    index: int,
    token: str,
    ttl: float,
    now: float,
) -> bool:
    """续租槽位操作锁；token 不匹配说明锁已失效/被抢占。"""
    if not 0 <= index < len(slots):
        return False
    slot = slots[index]
    if slot.lock != token:
        return False
    slot.lock_expires = now + ttl
    return True


def apply_rollback_acquire(
    slots: list[Slot],
    sessions: dict[str, dict[str, Any]],
    *,
    session: str,
    mark_degraded: bool,
    now: float,
) -> bool:
    """回滚 acquire 后失败的会话绑定。

    ``mark_degraded=False`` 时仅移除该会话；槽位无剩余会话则回 IDLE 并递增世代。
    ``mark_degraded=True`` 表示清理失败，槽位转 DEGRADED 并保留会话记录供 rebuild
    统一清理。
    """
    meta = sessions.get(session)
    if not meta:
        return False
    try:
        index = int(meta.get("slot", -1))
    except (TypeError, ValueError):
        sessions.pop(session, None)
        return True
    if not 0 <= index < len(slots):
        sessions.pop(session, None)
        return True
    slot = slots[index]
    _expire_lock(slot, now)
    if slot.lock:
        return False
    if mark_degraded:
        slot.state = SlotState.DEGRADED
        return True
    slot.sessions.pop(session, None)
    sessions.pop(session, None)
    if not slot.sessions:
        slot.state = SlotState.IDLE
        slot.owner = ""
        slot.owner_user = ""
        slot.last_active = 0.0
        slot.generation += 1
    else:
        slot.last_active = now
    return True


def slot_snapshot(slots: list[Slot]) -> list[dict[str, Any]]:
    return [
        {
            "index": slot.index,
            "state": slot.state.value,
            "owner": slot.owner,
            "owner_user": slot.owner_user,
            "sessions": sorted(slot.sessions),
            "generation": slot.generation,
        }
        for slot in slots
    ]


class SlotLedger:
    """槽位账本异步端口。"""

    async def acquire(
        self,
        *,
        owner: str,
        agent: str,
        user: str,
        session: str,
        workspace_id: str,
        quota: int,
        sticky_ttl: float,
        session_limit: int = 0,
    ) -> AcquireOutcome:  # pragma: no cover - 接口声明
        raise NotImplementedError

    async def claim_stale_slot(
        self, *, token: str, sticky_ttl: float, lock_ttl: float
    ) -> Slot | None:  # pragma: no cover
        raise NotImplementedError

    async def finish_reclaim(
        self, index: int, *, token: str, success: bool
    ) -> bool:  # pragma: no cover
        raise NotImplementedError

    async def claim_session_release(
        self, session: str, *, token: str, lock_ttl: float
    ) -> Slot | None:  # pragma: no cover
        raise NotImplementedError

    async def finish_session_release(
        self, session: str, index: int, *, token: str, success: bool
    ) -> bool:  # pragma: no cover
        raise NotImplementedError

    async def claim_rebuild(
        self, index: int, *, token: str, lock_ttl: float
    ) -> Slot | None:  # pragma: no cover
        raise NotImplementedError

    async def finish_rebuild(
        self, index: int, *, token: str, success: bool
    ) -> bool:  # pragma: no cover
        raise NotImplementedError

    async def renew_operation_lock(
        self, index: int, *, token: str, ttl: float
    ) -> bool:  # pragma: no cover
        raise NotImplementedError

    async def rollback_acquire(
        self, session: str, *, mark_degraded: bool = False
    ) -> bool:  # pragma: no cover
        raise NotImplementedError

    async def touch_session(self, session: str) -> bool:  # pragma: no cover
        raise NotImplementedError

    async def session_slot(self, session: str) -> Slot | None:  # pragma: no cover
        raise NotImplementedError

    async def session_meta(
        self, session: str
    ) -> dict[str, Any] | None:  # pragma: no cover
        raise NotImplementedError

    async def snapshot(self) -> list[dict[str, Any]]:  # pragma: no cover
        raise NotImplementedError

    async def claim_prewarm(
        self, token: str, ttl: float
    ) -> bool:  # pragma: no cover
        raise NotImplementedError

    async def finish_prewarm(self, token: str) -> bool:  # pragma: no cover
        raise NotImplementedError

    async def renew_prewarm(self, token: str, ttl: float) -> bool:  # pragma: no cover
        raise NotImplementedError

    async def health_check(self) -> bool:  # pragma: no cover
        raise NotImplementedError

    async def close(self) -> None:  # pragma: no cover
        return None


class MemorySlotLedger(SlotLedger):
    """进程内槽位账本：供单测与显式 `ADP_SESSION_SLOT_LEDGER=memory` 使用。"""

    def __init__(
        self,
        *,
        slots: int,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if int(slots) <= 0:
            raise ValueError("slots 必须为正整数")
        self._slots = [Slot(index=i) for i in range(int(slots))]
        self._sessions: dict[str, dict[str, Any]] = {}
        self._clock = clock or time.monotonic
        self._lock = asyncio.Lock()
        self._prewarm_token = ""
        self._prewarm_expires = 0.0

    async def acquire(
        self,
        *,
        owner: str,
        agent: str,
        user: str,
        session: str,
        workspace_id: str,
        quota: int,
        sticky_ttl: float,
        session_limit: int = 0,
    ) -> AcquireOutcome:
        async with self._lock:
            outcome = apply_acquire(
                self._slots,
                self._sessions,
                owner=owner,
                agent=agent,
                user=user,
                session=session,
                workspace_id=workspace_id,
                quota=quota,
                sticky_ttl=sticky_ttl,
                session_limit=session_limit,
                now=float(self._clock()),
            )
            return outcome

    async def claim_stale_slot(
        self, *, token: str, sticky_ttl: float, lock_ttl: float
    ) -> Slot | None:
        async with self._lock:
            return apply_claim_stale(
                self._slots,
                token=token,
                sticky_ttl=sticky_ttl,
                lock_ttl=lock_ttl,
                now=float(self._clock()),
            )

    async def finish_reclaim(
        self, index: int, *, token: str, success: bool
    ) -> bool:
        async with self._lock:
            return apply_finish_reclaim(
                self._slots,
                self._sessions,
                index=index,
                token=token,
                success=success,
            )

    async def claim_session_release(
        self, session: str, *, token: str, lock_ttl: float
    ) -> Slot | None:
        async with self._lock:
            return apply_claim_session_release(
                self._slots,
                self._sessions,
                session=session,
                token=token,
                lock_ttl=lock_ttl,
                now=float(self._clock()),
            )

    async def finish_session_release(
        self, session: str, index: int, *, token: str, success: bool
    ) -> bool:
        async with self._lock:
            return apply_finish_session_release(
                self._slots,
                self._sessions,
                session=session,
                index=index,
                token=token,
                success=success,
                now=float(self._clock()),
            )

    async def claim_rebuild(
        self, index: int, *, token: str, lock_ttl: float
    ) -> Slot | None:
        async with self._lock:
            return apply_claim_rebuild(
                self._slots,
                index=index,
                token=token,
                lock_ttl=lock_ttl,
                now=float(self._clock()),
            )

    async def finish_rebuild(
        self, index: int, *, token: str, success: bool
    ) -> bool:
        async with self._lock:
            return apply_finish_rebuild(
                self._slots,
                self._sessions,
                index=index,
                token=token,
                success=success,
            )

    async def renew_operation_lock(
        self, index: int, *, token: str, ttl: float
    ) -> bool:
        async with self._lock:
            return apply_renew_operation_lock(
                self._slots,
                index=index,
                token=token,
                ttl=ttl,
                now=float(self._clock()),
            )

    async def rollback_acquire(
        self, session: str, *, mark_degraded: bool = False
    ) -> bool:
        async with self._lock:
            return apply_rollback_acquire(
                self._slots,
                self._sessions,
                session=session,
                mark_degraded=mark_degraded,
                now=float(self._clock()),
            )

    async def touch_session(self, session: str) -> bool:
        async with self._lock:
            return apply_touch(
                self._slots,
                self._sessions,
                session=session,
                now=float(self._clock()),
            )

    async def session_slot(self, session: str) -> Slot | None:
        async with self._lock:
            return find_session_slot(
                self._slots, self._sessions, session
            )

    async def session_meta(self, session: str) -> dict[str, Any] | None:
        async with self._lock:
            meta = self._sessions.get(session)
            return dict(meta) if meta is not None else None

    async def snapshot(self) -> list[dict[str, Any]]:
        async with self._lock:
            return slot_snapshot(self._slots)

    async def claim_prewarm(self, token: str, ttl: float) -> bool:
        async with self._lock:
            now = float(self._clock())
            if self._prewarm_token and self._prewarm_expires > now:
                return False
            self._prewarm_token = token
            self._prewarm_expires = now + ttl
            return True

    async def finish_prewarm(self, token: str) -> bool:
        async with self._lock:
            if self._prewarm_token != token:
                return False
            self._prewarm_token = ""
            self._prewarm_expires = 0.0
            return True

    async def renew_prewarm(self, token: str, ttl: float) -> bool:
        async with self._lock:
            now = float(self._clock())
            if self._prewarm_token != token:
                return False
            if self._prewarm_expires <= now:
                self._prewarm_token = ""
                self._prewarm_expires = 0.0
                return False
            self._prewarm_expires = now + ttl
            return True

    async def health_check(self) -> bool:
        return True


class RedisSlotLedger(SlotLedger):
    """Redis 槽位账本：多副本共享状态与乐观事务。

    状态全部保存在两个 hash（每槽位一条 JSON、每会话一条 JSON）中；所有状态
    变更在 `WATCH slots sessions` 后的 `MULTI/EXEC` 内提交，冲突自动重试。
    槽位操作锁作为槽位记录的 `lock/lock_expires` 字段参与同一事务，无需额外
    锁 key；完成操作必须携带匹配 token，防止过期租约误提交。
    """

    TRANSACTION_RETRIES = 32

    def __init__(
        self,
        *,
        slots: int,
        tenant: str = "default",
        redis_host: str = "127.0.0.1",
        redis_port: int = 6379,
        redis_password: str = "",
        redis_db: int = 0,
        clock: Callable[[], float] | None = None,
        client: Any | None = None,
        on_close: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        if int(slots) <= 0:
            raise ValueError("slots 必须为正整数")
        self._slots = int(slots)
        self._tenant = tenant or "default"
        self._redis_host = redis_host or "127.0.0.1"
        self._redis_port = int(redis_port)
        self._redis_password = redis_password or ""
        self._redis_db = int(redis_db or 0)
        self._clock = clock
        self._client = client
        self._owns_client = client is None
        self._on_close = on_close
        self._client_lock = asyncio.Lock()
        # 所有键共用 Redis Cluster hash tag（``{...}``），保证 WATCH/MULTI
        # 跨键事务与 Lua/多键操作落在同一 hash slot。
        key_tag = f"bocomadp:session-slot:{self._tenant}"
        self._key_prefix = f"{{{key_tag}}}"
        self._slots_key = f"{self._key_prefix}:slots"
        self._sessions_key = f"{self._key_prefix}:sessions"
        self._prewarm_key = f"{self._key_prefix}:prewarm"

    async def _redis(self) -> Any:
        if self._client is not None:
            return self._client
        async with self._client_lock:
            if self._client is None:
                import redis.asyncio as aioredis

                self._client = aioredis.Redis(
                    host=self._redis_host,
                    port=self._redis_port,
                    password=self._redis_password or None,
                    db=self._redis_db,
                    decode_responses=True,
                    socket_connect_timeout=5,
                    socket_timeout=5,
                )
        return self._client

    async def _now(self) -> float:
        if self._clock is not None:
            return float(self._clock())
        client = await self._redis()
        seconds, micros = await client.time()
        return float(int(seconds)) + float(int(micros)) / 1_000_000

    def _parse_slots(self, raw: dict[str, str]) -> list[Slot]:
        slots = [Slot(index=i) for i in range(self._slots)]
        for key, value in raw.items():
            try:
                index = int(key)
            except (TypeError, ValueError):
                continue
            if 0 <= index < self._slots:
                slots[index] = slot_from_json(index, value)
        return slots

    @staticmethod
    def _parse_sessions(
        raw: dict[str, str]
    ) -> dict[str, dict[str, Any]]:
        sessions: dict[str, dict[str, Any]] = {}
        for sid, value in raw.items():
            try:
                sessions[sid] = meta_from_json(value)
            except Exception:  # noqa: BLE001 - 坏记录按缺失处理
                continue
        return sessions

    async def _read_state(
        self,
    ) -> tuple[list[Slot], dict[str, dict[str, Any]]]:
        client = await self._redis()
        raw_slots = await client.hgetall(self._slots_key)
        raw_sessions = await client.hgetall(self._sessions_key)
        return self._parse_slots(raw_slots), self._parse_sessions(raw_sessions)

    async def _transact(
        self,
        fn: Callable[
            [list[Slot], dict[str, dict[str, Any]], float],
            Any,
        ],
    ) -> Any:
        from redis.exceptions import WatchError

        client = await self._redis()
        for _ in range(self.TRANSACTION_RETRIES):
            pipe = client.pipeline(transaction=True)
            try:
                await pipe.watch(self._slots_key, self._sessions_key)
                raw_slots = await pipe.hgetall(self._slots_key)
                raw_sessions = await pipe.hgetall(self._sessions_key)
                slots = self._parse_slots(raw_slots)
                sessions = self._parse_sessions(raw_sessions)
                now = await self._now()
                result = fn(slots, sessions, now)

                new_slots = {
                    str(slot.index): slot_to_json(slot) for slot in slots
                }
                new_sessions = {
                    sid: meta_to_json(meta)
                    for sid, meta in sessions.items()
                }
                slots_set = {
                    key: value
                    for key, value in new_slots.items()
                    if raw_slots.get(key) != value
                }
                slots_del = [
                    key for key in raw_slots if key not in new_slots
                ]
                sessions_set = {
                    key: value
                    for key, value in new_sessions.items()
                    if raw_sessions.get(key) != value
                }
                sessions_del = [
                    key for key in raw_sessions if key not in new_sessions
                ]

                if slots_set or slots_del or sessions_set or sessions_del:
                    pipe.multi()
                    for key, value in slots_set.items():
                        pipe.hset(self._slots_key, key, value)
                    if slots_del:
                        pipe.hdel(self._slots_key, *slots_del)
                    for key, value in sessions_set.items():
                        pipe.hset(self._sessions_key, key, value)
                    if sessions_del:
                        pipe.hdel(self._sessions_key, *sessions_del)
                    await pipe.execute()
                else:
                    await pipe.unwatch()
                return result
            except WatchError:
                continue
            finally:
                await pipe.reset()
        raise RuntimeError("槽位账本事务冲突重试次数超限")

    async def acquire(
        self,
        *,
        owner: str,
        agent: str,
        user: str,
        session: str,
        workspace_id: str,
        quota: int,
        sticky_ttl: float,
        session_limit: int = 0,
    ) -> AcquireOutcome:
        return await self._transact(
            lambda slots, sessions, now: apply_acquire(
                slots,
                sessions,
                owner=owner,
                agent=agent,
                user=user,
                session=session,
                workspace_id=workspace_id,
                quota=quota,
                sticky_ttl=sticky_ttl,
                session_limit=session_limit,
                now=now,
            )
        )

    async def claim_stale_slot(
        self, *, token: str, sticky_ttl: float, lock_ttl: float
    ) -> Slot | None:
        return await self._transact(
            lambda slots, sessions, now: apply_claim_stale(
                slots,
                token=token,
                sticky_ttl=sticky_ttl,
                lock_ttl=lock_ttl,
                now=now,
            )
        )

    async def finish_reclaim(
        self, index: int, *, token: str, success: bool
    ) -> bool:
        return await self._transact(
            lambda slots, sessions, now: apply_finish_reclaim(
                slots,
                sessions,
                index=index,
                token=token,
                success=success,
            )
        )

    async def claim_session_release(
        self, session: str, *, token: str, lock_ttl: float
    ) -> Slot | None:
        return await self._transact(
            lambda slots, sessions, now: apply_claim_session_release(
                slots,
                sessions,
                session=session,
                token=token,
                lock_ttl=lock_ttl,
                now=now,
            )
        )

    async def finish_session_release(
        self, session: str, index: int, *, token: str, success: bool
    ) -> bool:
        return await self._transact(
            lambda slots, sessions, now: apply_finish_session_release(
                slots,
                sessions,
                session=session,
                index=index,
                token=token,
                success=success,
                now=now,
            )
        )

    async def claim_rebuild(
        self, index: int, *, token: str, lock_ttl: float
    ) -> Slot | None:
        return await self._transact(
            lambda slots, sessions, now: apply_claim_rebuild(
                slots,
                index=index,
                token=token,
                lock_ttl=lock_ttl,
                now=now,
            )
        )

    async def finish_rebuild(
        self, index: int, *, token: str, success: bool
    ) -> bool:
        return await self._transact(
            lambda slots, sessions, now: apply_finish_rebuild(
                slots,
                sessions,
                index=index,
                token=token,
                success=success,
            )
        )

    async def renew_operation_lock(
        self, index: int, *, token: str, ttl: float
    ) -> bool:
        return await self._transact(
            lambda slots, sessions, now: apply_renew_operation_lock(
                slots,
                index=index,
                token=token,
                ttl=ttl,
                now=now,
            )
        )

    async def rollback_acquire(
        self, session: str, *, mark_degraded: bool = False
    ) -> bool:
        return await self._transact(
            lambda slots, sessions, now: apply_rollback_acquire(
                slots,
                sessions,
                session=session,
                mark_degraded=mark_degraded,
                now=now,
            )
        )

    async def touch_session(self, session: str) -> bool:
        return await self._transact(
            lambda slots, sessions, now: apply_touch(
                slots,
                sessions,
                session=session,
                now=now,
            )
        )

    async def session_slot(self, session: str) -> Slot | None:
        slots, sessions = await self._read_state()
        return find_session_slot(slots, sessions, session)

    async def session_meta(self, session: str) -> dict[str, Any] | None:
        client = await self._redis()
        raw = await client.hget(self._sessions_key, session)
        if raw is None:
            return None
        return meta_from_json(raw)

    async def snapshot(self) -> list[dict[str, Any]]:
        slots, _ = await self._read_state()
        return slot_snapshot(slots)

    async def claim_prewarm(self, token: str, ttl: float) -> bool:
        client = await self._redis()
        ok = await client.set(
            self._prewarm_key,
            token,
            nx=True,
            px=max(1, int(ttl * 1000)),
        )
        return bool(ok)

    async def finish_prewarm(self, token: str) -> bool:
        from redis.exceptions import WatchError

        client = await self._redis()
        for _ in range(self.TRANSACTION_RETRIES):
            pipe = client.pipeline(transaction=True)
            try:
                await pipe.watch(self._prewarm_key)
                current = await pipe.get(self._prewarm_key)
                if current != token:
                    await pipe.unwatch()
                    return False
                pipe.multi()
                pipe.delete(self._prewarm_key)
                await pipe.execute()
                return True
            except WatchError:
                continue
            finally:
                await pipe.reset()
        raise RuntimeError("预热租约释放冲突重试次数超限")

    async def renew_prewarm(self, token: str, ttl: float) -> bool:
        from redis.exceptions import WatchError

        client = await self._redis()
        for _ in range(self.TRANSACTION_RETRIES):
            pipe = client.pipeline(transaction=True)
            try:
                await pipe.watch(self._prewarm_key)
                current = await pipe.get(self._prewarm_key)
                if current != token:
                    await pipe.unwatch()
                    return False
                pipe.multi()
                pipe.pexpire(self._prewarm_key, max(1, int(ttl * 1000)))
                await pipe.execute()
                return True
            except WatchError:
                continue
            finally:
                await pipe.reset()
        raise RuntimeError("预热租约续租冲突重试次数超限")

    async def health_check(self) -> bool:
        client = await self._redis()
        return bool(await client.ping())

    async def close(self) -> None:
        if self._on_close is not None:
            await self._on_close()
            self._on_close = None
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None


def build_slot_ledger(
    *,
    backend: str,
    slots: int,
    tenant: str = "default",
    redis_host: str = "127.0.0.1",
    redis_port: int = 6379,
    redis_password: str = "",
    redis_db: int = 0,
    clock: Callable[[], float] | None = None,
    client: Any | None = None,
) -> SlotLedger:
    """按配置构造槽位账本；默认 Redis，测试可用 memory。"""
    normalized = (backend or "redis").strip().lower()
    if normalized == "memory":
        return MemorySlotLedger(slots=slots, clock=clock)
    if normalized == "redis":
        return RedisSlotLedger(
            slots=slots,
            tenant=tenant,
            redis_host=redis_host,
            redis_port=redis_port,
            redis_password=redis_password,
            redis_db=redis_db,
            clock=clock,
            client=client,
        )
    raise ValueError(
        "ADP_SESSION_SLOT_LEDGER 仅支持 redis 或 memory"
    )


__all__ = [
    "SlotState",
    "Slot",
    "AcquireOutcome",
    "SlotCapacityError",
    "SlotLedger",
    "MemorySlotLedger",
    "RedisSlotLedger",
    "build_slot_ledger",
    "DEFAULT_LOCK_TTL",
    "slot_to_json",
    "slot_from_json",
    "meta_to_json",
    "meta_from_json",
]
