"""槽位粘滞与归还复用管理器（槽位状态经 SlotLedger 共享）。

槽位状态、会话绑定、配额计数与槽位操作锁统一由 :class:`SlotLedger` 维护：
默认 Redis 实现支持平台多副本共享账本，内存实现供单测与显式降级配置使用。
本模块只负责会话文件搬运与归还闸门编排，不依赖具体执行后端；执行环境通过
``on_before_clear`` / ``on_clear_session`` / ``on_stage_out`` 钩子注入。
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Awaitable, Callable

from .session_archive import SessionArchiveWriter, archive_key
from .slot_ledger import (
    DEFAULT_LOCK_TTL,
    MemorySlotLedger,
    Slot,
    SlotCapacityError,
    SlotLedger,
    SlotState,
)

logger = logging.getLogger("bocomadp.adapters.slot_pool")


class SlotReclaimError(RuntimeError):
    """归还流程失败：归档/清空/停止动作任一步异常。"""


# 归还前动作：停止该槽位上的 agent/网关进程；抛异常则槽位转 DEGRADED。
BeforeClearHook = Callable[[int], Awaitable[None]]

# 会话文件清空钩子：``(slot_index, session) -> None``。默认宿主删除；生产
# 由接入层注入"经沙箱后端删除"的实现——容器内 root 建的文件宿主无权删，
# 必须由工作区所有者（沙箱 backend）在容器内执行 rm -rf。抛异常转 DEGRADED。
ClearSessionHook = Callable[[int, str], Awaitable[None]]

# 会话归档钩子：``(slot_index, session, agent, user) -> None``。默认读宿主
# 目录；生产由接入层注入"经沙箱后端读取"的实现——K8s 工作区在 Pod 内，宿主
# 读不到，必须由 workspace backend 在沙箱内 read_file 后推回归档。抛异常转
# DEGRADED，不复用。钩子只负责"读工作区 → 写归档"，清空由 ClearSessionHook 负责。
StageOutHook = Callable[[int, str, str, str], Awaitable[None]]


def _new_token() -> str:
    return uuid.uuid4().hex


def _record_slot_throttled(owner: str, reason: str) -> None:
    """槽位配额/容量拒绝信号（达到并发上限）；采集层 fail-open。"""
    try:
        from ....alerting import signals

        signals.emit_counter(
            signals.KIND_CONCURRENCY_THROTTLED,
            scope=f"{owner or 'global'}:{reason}",
        )
    except Exception:  # noqa: BLE001 - 预警采集永不影响会话激活
        logger.debug("slot pool: emit throttled signal failed", exc_info=True)


class SlotPool:
    """固定数量槽位的粘滞复用管理器。

    Args:
        slots: 槽位数量（并发容量上限）。
        archive: 会话归档存储端口。
        workdir_root: 槽位本地工作区根目录，结构 ``slot-{i}/sessions/{sid}``。
        sticky_idle_ttl: 槽位无活动超过该秒数即归还（粘滞窗口）。
        tenant: 归档键的租户前缀。
        clock: 单调时钟函数，测试注入；默认 time.monotonic（仅内存账本使用）。
        on_before_clear: 归还清空前的进程停止钩子，可选。
        ledger: 槽位账本；省略时使用内存账本。
        lock_ttl: 跨副本槽位操作锁租约（秒）。
    """

    def __init__(
        self,
        *,
        slots: int,
        archive: Any,
        workdir_root: str | Path,
        sticky_idle_ttl: float = 300.0,
        tenant: str = "default",
        clock: Callable[[], float] | None = None,
        on_before_clear: BeforeClearHook | None = None,
        on_clear_session: ClearSessionHook | None = None,
        on_stage_out: StageOutHook | None = None,
        ledger: SlotLedger | None = None,
        lock_ttl: float = DEFAULT_LOCK_TTL,
    ) -> None:
        if int(slots) <= 0:
            raise ValueError("slots 必须为正整数")
        self._slot_count = int(slots)
        self._archive = archive
        self._root = Path(workdir_root).resolve()
        self._ttl = float(sticky_idle_ttl)
        self._tenant = tenant
        self._clock = clock or time.monotonic
        self._lock_ttl = float(lock_ttl)
        self._on_before_clear = on_before_clear
        self._on_clear_session = on_clear_session
        self._on_stage_out = on_stage_out
        self._ledger: SlotLedger = ledger or MemorySlotLedger(
            slots=self._slot_count, clock=self._clock
        )
        self._metrics: dict[str, int] = {
            "acquire_total": 0,
            "acquire_failed": 0,
            "release_total": 0,
            "release_failed": 0,
            "sweep_total": 0,
            "sweep_reclaimed": 0,
            "sweep_failed": 0,
            "rebuild_total": 0,
            "rebuild_failed": 0,
            "rollback_total": 0,
            "rollback_degraded": 0,
            "lock_renew_failures": 0,
        }

    def _inc_metric(self, name: str, amount: int = 1) -> None:
        self._metrics[name] = self._metrics.get(name, 0) + amount

    def _slot_dir(self, slot: Slot) -> Path:
        return self._slot_dir_by_index(slot.index)

    def _slot_dir_by_index(self, index: int) -> Path:
        return self._root / f"slot-{index}"

    def slot_root(self, index: int) -> Path:
        """槽位根目录；作为沙箱工作区的挂载源，索引稳定，可跨用户复用。

        ``shared/``（skills/.mcp，agent 级资产）与 ``sessions/``（会话数据）
        共存于此；归还只清空 ``sessions/``，不触碰 ``shared/``，符合"技能
        不随会话归档"的语义。
        """
        return self._slot_dir_by_index(index)

    def _session_dir(self, slot: Slot, session: str) -> Path:
        return self._slot_dir(slot) / "sessions" / session

    def _key(self, agent: str, user: str, session: str) -> str:
        return archive_key(
            tenant=self._tenant,
            agent=agent,
            user=user,
            session=session,
        )

    async def _stage_in(
        self, slot: Slot, *, agent: str, user: str, session: str
    ) -> None:
        """从归档恢复会话工作区到本地目录；无归档则建空目录。"""
        target = self._session_dir(slot, session)
        target.mkdir(parents=True, exist_ok=True)
        key = self._key(agent, user, session)
        for rel in await self._archive.list(key):
            data = await self._archive.get(key, rel)
            if data is None:
                continue
            dest = target.joinpath(*rel.split("/"))
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)

    async def _stage_out_session(
        self, slot: Slot, session: str, agent: str
    ) -> None:
        """归档一个会话的本地工作区，并在成功后清空该会话本地子树。

        归档成功即把对象存储作为权威源，本地副本立即失效——这样同一槽位
        仍有其它会话（粘滞期内）时，被关闭会话的文件也不会残留在宿主目录，
        不会在后续跨用户归还前泄漏。若归档/删除任一步失败，抛异常由调用方
        转 DEGRADED，槽位不复用。
        """
        if self._on_stage_out is not None:
            # 生产：由沙箱 backend 在 Pod/容器内读取工作区文件并写归档；
            # K8s 工作区宿主不可见，不能走下面的宿主目录读取。
            await self._on_stage_out(
                slot.index, session, agent, slot.owner_user
            )
        else:
            source = self._session_dir(slot, session)
            key = self._key(agent, slot.owner_user, session)
            writer: SessionArchiveWriter = await self._archive.begin_write(
                key
            )
            try:
                if source.is_dir():
                    for path in source.rglob("*"):
                        if path.is_file():
                            rel = path.relative_to(source).as_posix()
                            await writer.put(rel, path.read_bytes())
                await writer.commit()
            except BaseException:
                try:
                    await writer.abort()
                except Exception:  # noqa: BLE001 - 清理失败不覆盖原始异常
                    logger.warning(
                        "会话 %r 归档事务回滚失败 (slot=%d)",
                        session,
                        slot.index,
                        exc_info=True,
                    )
                raise
        await self._clear_session_files(slot.index, session)

    async def _clear_session_files(self, slot_index: int, session: str) -> None:
        """清空一个会话的本地工作区：注入钩子优先，否则宿主删除。"""
        if self._on_clear_session is not None:
            await self._on_clear_session(slot_index, session)
            return
        source = self._slot_dir_by_index(slot_index) / "sessions" / session
        if source.is_dir():
            shutil.rmtree(source)

    async def _stage_out(self, slot: Slot) -> None:
        """把槽位本地所有会话工作区归档到对象存储（按会话键）。"""
        for session, agent in list(slot.sessions.items()):
            await self._stage_out_session(slot, session, agent)

    async def _clear(self, slot: Slot) -> None:
        """归还前闸门：清空会话工作区，保留 shared/（skills/.mcp）。

        只删 ``sessions/`` 子树而非整个槽位目录——槽位目录是沙箱工作区的
        挂载源，必须稳定存在；shared/ 是 agent 级资产，不随会话归还清空。
        """
        if self._on_clear_session is not None:
            for session in list(slot.sessions):
                await self._on_clear_session(slot.index, session)
            return
        sessions = self._slot_dir(slot) / "sessions"
        if sessions.is_dir():
            shutil.rmtree(sessions)

    @contextlib.asynccontextmanager
    async def _hold_operation_lock(
        self, slot_index: int, token: str
    ) -> AsyncIterator[None]:
        """持锁期间周期续租，避免大工作区归档/清空超过初始锁租约。"""
        stop = asyncio.Event()
        interval = max(self._lock_ttl / 3.0, 0.05)

        async def renew_loop() -> None:
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=interval)
                    return
                except asyncio.TimeoutError:
                    pass
                try:
                    ok = await self._ledger.renew_operation_lock(
                        slot_index, token=token, ttl=self._lock_ttl
                    )
                except Exception:  # noqa: BLE001 - 续租失败由最终 token 校验兜底
                    self._inc_metric("lock_renew_failures")
                    logger.warning(
                        "槽位 %d 操作锁续租异常", slot_index, exc_info=True
                    )
                    return
                if not ok:
                    self._inc_metric("lock_renew_failures")
                    logger.warning(
                        "槽位 %d 操作锁续租失败，锁可能已被其他副本抢占",
                        slot_index,
                    )
                    return

        task = asyncio.create_task(renew_loop())
        try:
            yield
        finally:
            stop.set()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    async def _reclaim_claimed(self, slot: Slot, token: str) -> None:
        """对已领锁的超时槽位执行归还：stage-out → 停进程 → 清空。"""
        async with self._hold_operation_lock(slot.index, token):
            try:
                await self._stage_out(slot)
                if self._on_before_clear is not None:
                    await self._on_before_clear(slot.index)
                await self._clear(slot)
            except Exception as exc:  # noqa: BLE001 - 闸门失败转 DEGRADED
                committed = await self._ledger.finish_reclaim(
                    slot.index, token=token, success=False
                )
                if not committed:
                    logger.warning(
                        "槽位 %d 归还失败状态提交未生效：锁已失效",
                        slot.index,
                    )
                raise SlotReclaimError(
                    f"槽位 {slot.index} 归还失败，已标记 DEGRADED"
                ) from exc
            ok = await self._ledger.finish_reclaim(
                slot.index, token=token, success=True
            )
            if not ok:
                raise SlotReclaimError(
                    f"槽位 {slot.index} 回收提交失败：锁已失效"
                )

    async def acquire(
        self,
        *,
        agent: str,
        user: str,
        session: str,
        owner: str | None = None,
        quota: int = 0,
        stage_in: bool = True,
        workspace_id: str = "",
        session_limit: int = 0,
    ) -> Slot:
        """为会话申请槽位：粘滞命中复用，否则在配额内占用空闲/超时槽位。

        ``owner`` 是配额分组键（业务场景 owner 或全局 ``debug``），缺省为
        ``agent``（配置归属键）；``quota`` 是该分组的容器配额（0=不限）。
        粘滞按 ``(owner, user)`` 分组——同用户在同一场景的多个对话粘滞到
        同一容器，不同场景各自独立；``session_limit`` 是同一容器内的会话
        数上限（0=不限），达到上限后不再粘滞复用，转占新的空闲容器。
        分配、配额统计与超时回收均经共享账本原子完成；``stage_in=False`` 时
        跳过归档恢复，仅绑定与刷新活跃时间。
        """
        owner = (owner or agent).strip() or agent
        self._inc_metric("acquire_total")
        for _ in range(self._slot_count + 2):
            outcome = await self._ledger.acquire(
                owner=owner,
                agent=agent,
                user=user,
                session=session,
                workspace_id=workspace_id or "",
                quota=quota,
                sticky_ttl=self._ttl,
                session_limit=session_limit,
            )
            if outcome.status == "ok" and outcome.slot is not None:
                slot = outcome.slot
                if stage_in:
                    try:
                        await self._stage_in(
                            slot, agent=agent, user=user, session=session
                        )
                    except Exception:
                        self._inc_metric("acquire_failed")
                        try:
                            await self.rollback_session(session)
                        except Exception:  # noqa: BLE001 - 保留原始失败
                            logger.warning(
                                "槽位 %d 会话 %r stage-in 失败回滚异常",
                                slot.index,
                                session,
                                exc_info=True,
                            )
                        raise
                return slot
            if outcome.status == "quota":
                self._inc_metric("acquire_failed")
                _record_slot_throttled(owner, "quota")
                raise SlotCapacityError(
                    outcome.message
                    or f"场景 {owner} 的容器配额已用尽（上限 {quota}）"
                )
            if outcome.status == "need_reclaim":
                token = _new_token()
                stale = await self._ledger.claim_stale_slot(
                    token=token,
                    sticky_ttl=self._ttl,
                    lock_ttl=self._lock_ttl,
                )
                if stale is None:
                    continue
                try:
                    await self._reclaim_claimed(stale, token)
                except SlotReclaimError:
                    continue
                continue
            if outcome.status == "need_rebuild" and outcome.slot is not None:
                # 同会话原槽位降级：先完成清理重建再重试分配。
                await self.rebuild(outcome.slot.index)
                continue
            self._inc_metric("acquire_failed")
            _record_slot_throttled(owner, "capacity")
            raise SlotCapacityError(
                outcome.message or "无可用槽位（全部占用或损坏）"
            )
        self._inc_metric("acquire_failed")
        _record_slot_throttled(owner, "capacity")
        raise SlotCapacityError("无可用槽位（全部占用或损坏）")

    async def session_slot(self, session: str) -> Slot | None:
        """返回会话当前绑定的槽位；未绑定返回 None（不触发创建）。"""
        return await self._ledger.session_slot(session)

    async def session_meta(self, session: str) -> dict[str, Any] | None:
        """返回会话的槽位元数据（跨副本恢复 workspace 用）。"""
        return await self._ledger.session_meta(session)

    async def touch_session(self, session: str) -> bool:
        """刷新会话所在槽位活跃时间（run 心跳）。"""
        return await self._ledger.touch_session(session)

    async def release(self, *, session: str) -> None:
        """会话结束：移除会话；槽位无剩余会话时立即归还供其他用户使用。"""
        self._inc_metric("release_total")
        token = _new_token()
        slot = await self._ledger.claim_session_release(
            session, token=token, lock_ttl=self._lock_ttl
        )
        if slot is None:
            meta = await self._ledger.session_meta(session)
            if meta is not None:
                try:
                    meta_index = int(meta.get("slot", -1))
                except (TypeError, ValueError):
                    meta_index = -1
                snap = await self._ledger.snapshot()
                degraded = (
                    0 <= meta_index < len(snap)
                    and snap[meta_index]["state"]
                    == SlotState.DEGRADED.value
                )
                if not degraded:
                    # 并发归还可能刚完成并移除元数据，复核后再判定锁竞争。
                    if await self._ledger.session_meta(session) is None:
                        return
                    self._inc_metric("release_failed")
                    raise SlotReclaimError(
                        f"会话 {session!r} 归还未能取得槽位锁"
                    )
            return
        agent = slot.sessions.get(session, "")
        remaining = len(slot.sessions) > 1
        async with self._hold_operation_lock(slot.index, token):
            try:
                await self._stage_out_session(slot, session, agent)
                if not remaining:
                    slot.sessions.pop(session, None)
                    if self._on_before_clear is not None:
                        await self._on_before_clear(slot.index)
                    await self._clear(slot)
            except Exception as exc:  # noqa: BLE001 - 闸门失败转 DEGRADED
                self._inc_metric("release_failed")
                committed = await self._ledger.finish_session_release(
                    session, slot.index, token=token, success=False
                )
                if not committed:
                    logger.warning(
                        "会话 %r 归还失败状态提交未生效：槽位 %d 锁已失效",
                        session,
                        slot.index,
                    )
                raise SlotReclaimError(
                    f"槽位 {slot.index} 归还失败，已标记 DEGRADED"
                ) from exc
            ok = await self._ledger.finish_session_release(
                session, slot.index, token=token, success=True
            )
            if not ok:
                self._inc_metric("release_failed")
                raise SlotReclaimError(
                    f"槽位 {slot.index} 归还提交失败：锁已失效"
                )

    async def rollback_session(
        self, session: str, *, clear_files: bool = True
    ) -> None:
        """acquire 后初始化失败时回滚绑定：按需清理半成品并释放槽位占用。"""
        self._inc_metric("rollback_total")
        meta = await self._ledger.session_meta(session)
        if not meta:
            return
        try:
            index = int(meta.get("slot", -1))
        except (TypeError, ValueError):
            index = -1
        mark_degraded = False
        if clear_files and index >= 0:
            try:
                await self._clear_session_files(index, session)
            except Exception:  # noqa: BLE001 - 清理失败转 DEGRADED
                mark_degraded = True
                self._inc_metric("rollback_degraded")
                logger.warning(
                    "槽位 %d 会话 %r acquire 回滚清理失败，转 DEGRADED",
                    index,
                    session,
                    exc_info=True,
                )
        await self._ledger.rollback_acquire(
            session, mark_degraded=mark_degraded
        )

    async def sweep(self) -> int:
        """回收超时槽位，返回回收数量（DEGRADED 不计入）。"""
        self._inc_metric("sweep_total")
        reclaimed = 0
        while True:
            token = _new_token()
            slot = await self._ledger.claim_stale_slot(
                token=token,
                sticky_ttl=self._ttl,
                lock_ttl=self._lock_ttl,
            )
            if slot is None:
                break
            try:
                await self._reclaim_claimed(slot, token)
                reclaimed += 1
                self._inc_metric("sweep_reclaimed")
            except SlotReclaimError:
                self._inc_metric("sweep_failed")
                continue
        return reclaimed

    async def rebuild(self, index: int) -> None:
        """重建 DEGRADED 槽位（清理残留会话后状态复位）。"""
        self._inc_metric("rebuild_total")
        token = _new_token()
        slot = await self._ledger.claim_rebuild(
            index, token=token, lock_ttl=self._lock_ttl
        )
        if slot is None:
            return
        async with self._hold_operation_lock(slot.index, token):
            try:
                await self._clear(slot)
            except Exception:
                self._inc_metric("rebuild_failed")
                committed = await self._ledger.finish_rebuild(
                    index, token=token, success=False
                )
                if not committed:
                    logger.warning(
                        "槽位 %d 重建失败状态提交未生效：锁已失效", index
                    )
                raise
            ok = await self._ledger.finish_rebuild(
                index, token=token, success=True
            )
            if not ok:
                self._inc_metric("rebuild_failed")
                raise SlotReclaimError(
                    f"槽位 {index} 重建提交失败：锁已失效"
                )

    async def snapshot(self) -> list[dict[str, Any]]:
        """槽位状态快照（供验证与排障）。"""
        return await self._ledger.snapshot()

    async def claim_prewarm(self, token: str, ttl: float) -> bool:
        """领取预热租约，避免多副本同时重复预热同一批槽位 Pod。"""
        return await self._ledger.claim_prewarm(token, ttl)

    async def renew_prewarm(self, token: str, ttl: float) -> bool:
        """续租预热租约；token 不匹配（被其他副本接管/过期）返回 False。"""
        return await self._ledger.renew_prewarm(token, ttl)

    async def finish_prewarm(self, token: str) -> bool:
        """释放预热租约；仅当前持有该 token 时成功。"""
        return await self._ledger.finish_prewarm(token)

    async def health_check(self) -> bool:
        """账本存储连通性探活（启动预热前调用）。"""
        return await self._ledger.health_check()

    async def metrics(self) -> dict[str, int]:
        """观测快照：操作计数 + 当前槽位状态计数。"""
        snap = await self._ledger.snapshot()
        result = dict(self._metrics)
        result["slots_idle"] = sum(
            1 for item in snap if item["state"] == SlotState.IDLE.value
        )
        result["slots_busy"] = sum(
            1 for item in snap if item["state"] == SlotState.BUSY.value
        )
        result["slots_degraded"] = sum(
            1 for item in snap if item["state"] == SlotState.DEGRADED.value
        )
        return result

    async def close(self) -> None:
        await self._ledger.close()


__all__ = [
    "SlotState",
    "Slot",
    "SlotPool",
    "SlotCapacityError",
    "SlotReclaimError",
]
