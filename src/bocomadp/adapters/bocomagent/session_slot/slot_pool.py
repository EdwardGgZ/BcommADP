"""槽位粘滞与归还复用管理器（研究原型，不改生产代码与 SDK whl）。

沙箱无状态化后，容器按槽位复用：同一用户的会话在粘滞窗口内集中到同一
槽位，闲置超时/会话关闭/跨用户切换时先归档并清空，再转为空闲供其他用户
使用。会话数据经 :class:`SessionArchiveStore` 外置，槽位本地目录只是运行时
缓存。

本模块只管槽位状态与文件迁移，不绑定 K8s/Docker——执行环境通过
``on_before_clear`` 回调注入停止 agent/网关的动作，便于本地原型与单测验证。
"""
from __future__ import annotations

import asyncio
import shutil
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Callable

from .session_archive import (
    SessionArchiveStore,
    archive_key,
)


class SlotState(str, Enum):
    IDLE = "idle"
    BUSY = "busy"
    DEGRADED = "degraded"


class SlotCapacityError(RuntimeError):
    """无可用槽位（全部占用或 DEGRADED）。"""


class SlotReclaimError(RuntimeError):
    """归还流程失败：归档/清空/停止动作任一步异常。"""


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


class SlotPool:
    """固定数量槽位的粘滞复用管理器。

    Args:
        slots: 槽位数量（并发容量上限）。
        archive: 会话归档存储端口。
        workdir_root: 槽位本地工作区根目录，结构 ``slot-{i}/sessions/{sid}``。
        sticky_idle_ttl: 槽位无活动超过该秒数即归还（粘滞窗口）。
        tenant: 归档键的租户前缀。
        clock: 单调时钟函数，测试注入；默认 time.monotonic。
        on_before_clear: 归还清空前的进程停止钩子，可选。
    """

    def __init__(
        self,
        *,
        slots: int,
        archive: SessionArchiveStore,
        workdir_root: str | Path,
        sticky_idle_ttl: float = 300.0,
        tenant: str = "default",
        clock: Callable[[], float] | None = None,
        on_before_clear: BeforeClearHook | None = None,
        on_clear_session: ClearSessionHook | None = None,
        on_stage_out: StageOutHook | None = None,
    ) -> None:
        if int(slots) <= 0:
            raise ValueError("slots 必须为正整数")
        self._slots = [
            Slot(index=i) for i in range(int(slots))
        ]
        self._archive = archive
        self._root = Path(workdir_root).resolve()
        self._ttl = float(sticky_idle_ttl)
        self._tenant = tenant
        self._clock = clock or time.monotonic
        self._on_before_clear = on_before_clear
        self._on_clear_session = on_clear_session
        self._on_stage_out = on_stage_out
        self._lock = asyncio.Lock()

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
            if not source.is_dir():
                return
            key = self._key(agent, slot.owner_user, session)
            for path in source.rglob("*"):
                if path.is_file():
                    rel = path.relative_to(source).as_posix()
                    await self._archive.put(key, rel, path.read_bytes())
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

    async def _reclaim(self, slot: Slot) -> None:
        """归还槽位：stage-out → 停进程 → 清空 → 转 IDLE。

        任一步失败即转 DEGRADED，不复用；由调用方（原型中由 ``rebuild``）
        决定重建后复位。
        """
        if slot.state == SlotState.IDLE:
            return
        try:
            await self._stage_out(slot)
            if self._on_before_clear is not None:
                await self._on_before_clear(slot.index)
            await self._clear(slot)
        except Exception as exc:  # noqa: BLE001 - 闸门失败转 DEGRADED
            slot.state = SlotState.DEGRADED
            slot.sessions.clear()
            raise SlotReclaimError(
                f"槽位 {slot.index} 归还失败，已标记 DEGRADED"
            ) from exc
        slot.state = SlotState.IDLE
        slot.owner = ""
        slot.owner_user = ""
        slot.sessions.clear()
        slot.last_active = 0.0

    def _bind(
        self, slot: Slot, *, owner: str, agent: str, user: str, session: str
    ) -> None:
        slot.state = SlotState.BUSY
        slot.owner = owner
        slot.owner_user = user
        slot.sessions[session] = agent
        slot.last_active = self._clock()

    def _used_by_owner(self, owner: str) -> int:
        """该配额分组当前占用的容器数（一个槽位算一个）。"""
        return sum(
            1
            for slot in self._slots
            if slot.state == SlotState.BUSY and slot.owner == owner
        )

    async def _occupy(
        self,
        slot: Slot,
        *,
        owner: str,
        agent: str,
        user: str,
        session: str,
        stage_in: bool,
    ) -> Slot:
        if stage_in:
            await self._stage_in(slot, agent=agent, user=user, session=session)
        self._bind(slot, owner=owner, agent=agent, user=user, session=session)
        return slot

    async def acquire(
        self,
        *,
        agent: str,
        user: str,
        session: str,
        owner: str | None = None,
        quota: int = 0,
        stage_in: bool = True,
    ) -> Slot:
        """为会话申请槽位：粘滞命中复用，否则在配额内占用空闲/超时槽位。

        ``owner`` 是配额分组键（业务场景 owner 或全局 ``debug``），缺省为
        ``agent``（配置归属键）；``quota`` 是该分组的容器配额（0=不限）。
        粘滞按 ``(owner, user)`` 分组——同用户在同一场景的多个对话粘滞到
        同一容器，不同场景各自独立。

        配额闸门与槽位分配在同一把锁内完成：统计该 owner 已占容器数，达到
        配额即拒绝，杜绝"过了闸机抢不到容器"。``stage_in=False`` 时跳过归档
        恢复，仅刷新绑定与活跃时间，避免重复获取 workspace 覆盖新产物。
        """
        owner = (owner or agent).strip() or agent
        async with self._lock:
            now = self._clock()
            # 1) 粘滞命中：同 owner 同用户仍持有且未超时
            for slot in self._slots:
                if (
                    slot.state == SlotState.BUSY
                    and slot.owner == owner
                    and slot.owner_user == user
                    and now - slot.last_active <= self._ttl
                ):
                    return await self._occupy(
                        slot, owner=owner, agent=agent, user=user,
                        session=session, stage_in=stage_in,
                    )

            # 2) 配额闸门：该 owner 已占容器数达到配额则拒绝（粘滞未命中时）
            if quota > 0 and self._used_by_owner(owner) >= quota:
                raise SlotCapacityError(
                    f"场景 {owner} 的容器配额已用尽（上限 {quota}）"
                )

            # 3) 空闲槽位
            for slot in self._slots:
                if slot.state == SlotState.IDLE:
                    return await self._occupy(
                        slot, owner=owner, agent=agent, user=user,
                        session=session, stage_in=stage_in,
                    )

            # 4) 其他用户的超时槽位：先归还再占用（归还后该 owner 占用 -1，
            #    但归还的是别的 owner 的槽，本 owner 配额不变，仍在上限内）
            for slot in self._slots:
                if (
                    slot.state == SlotState.BUSY
                    and now - slot.last_active > self._ttl
                ):
                    await self._reclaim(slot)
                    return await self._occupy(
                        slot, owner=owner, agent=agent, user=user,
                        session=session, stage_in=stage_in,
                    )

            raise SlotCapacityError("无可用槽位（全部占用或损坏）")

    def session_slot(self, session: str) -> Slot | None:
        """返回会话当前绑定的槽位；未绑定返回 None（不触发创建）。

        供接入层判断该会话是否已 stage-in：已绑定则后续 workspace 获取跳过
        恢复，避免覆盖运行期新写入的产物。
        """
        for slot in self._slots:
            if session in slot.sessions:
                return slot
        return None

    async def release(self, *, session: str) -> None:
        """会话结束：移除会话；槽位无剩余会话时立即归还供其他用户使用。"""
        async with self._lock:
            for slot in self._slots:
                if session in slot.sessions:
                    agent = slot.sessions[session]
                    # 先归档该会话文件，再移除会话记录；否则 _reclaim 的
                    # stage-out 遍历不到已移除的会话、丢失其产物。
                    await self._stage_out_session(slot, session, agent)
                    slot.sessions.pop(session, None)
                    slot.last_active = self._clock()
                    if not slot.sessions:
                        await self._reclaim(slot)
                    return

    async def sweep(self) -> int:
        """回收超时槽位，返回回收数量（DEGRADED 不计入）。"""
        reclaimed = 0
        async with self._lock:
            now = self._clock()
            for slot in self._slots:
                if (
                    slot.state == SlotState.BUSY
                    and now - slot.last_active > self._ttl
                ):
                    try:
                        await self._reclaim(slot)
                        reclaimed += 1
                    except SlotReclaimError:
                        continue
        return reclaimed

    async def rebuild(self, index: int) -> None:
        """重建 DEGRADED 槽位（原型中为状态复位；生产由 StatefulSet 重建 Pod）。"""
        async with self._lock:
            slot = self._slots[index]
            if slot.state != SlotState.DEGRADED:
                return
            await self._clear(slot)
            slot.state = SlotState.IDLE
            slot.owner = ""
            slot.owner_user = ""
            slot.sessions.clear()
            slot.last_active = 0.0

    def snapshot(self) -> list[dict[str, Any]]:
        """槽位状态快照（供验证与排障）。"""
        return [
            {
                "index": slot.index,
                "state": slot.state.value,
                "owner": slot.owner,
                "owner_user": slot.owner_user,
                "sessions": sorted(slot.sessions),
            }
            for slot in self._slots
        ]


__all__ = [
    "SlotState",
    "Slot",
    "SlotPool",
    "SlotCapacityError",
    "SlotReclaimError",
]
