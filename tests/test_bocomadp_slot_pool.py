"""槽位粘滞与归还复用管理器测试（研究原型）。"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from bocomadp.adapters.bocomagent.session_slot.session_archive import (
    LocalDirArchiveStore,
    archive_key,
)
from bocomadp.adapters.bocomagent.session_slot.slot_pool import (
    SlotCapacityError,
    SlotPool,
    SlotReclaimError,
    SlotState,
)


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class SlotPoolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.archive = LocalDirArchiveStore(self.root / "archive")
        self.clock = _Clock()
        self.cleared: list[int] = []

        async def on_clear(index: int) -> None:
            self.cleared.append(index)

        self.pool = SlotPool(
            slots=2,
            archive=self.archive,
            workdir_root=self.root / "work",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            on_before_clear=on_clear,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _key(self, agent: str, user: str, session: str) -> str:
        return archive_key(
            tenant="default", agent=agent, user=user, session=session
        )

    async def test_first_session_gets_slot_and_workdir(self) -> None:
        slot = await self.pool.acquire(
            agent="agent-1", user="alice", session="s1"
        )
        self.assertEqual(slot.index, 0)
        self.assertEqual(slot.state, SlotState.BUSY)
        self.assertTrue(
            (self.root / "work" / "slot-0" / "sessions" / "s1").is_dir()
        )

    async def test_same_user_sticky_reuses_same_slot(self) -> None:
        s1 = await self.pool.acquire(
            agent="agent-1", user="alice", session="s1"
        )
        s2 = await self.pool.acquire(
            agent="agent-1", user="alice", session="s2"
        )
        self.assertEqual(s1.index, s2.index)
        self.assertEqual(set(s2.sessions), {"s1", "s2"})

    async def test_session_limit_spills_to_second_container(self) -> None:
        slots = []
        for i in range(1, 7):
            slots.append(
                await self.pool.acquire(
                    agent="agent-1",
                    user="alice",
                    session=f"s{i}",
                    quota=2,
                    session_limit=3,
                )
            )
        # 每容器上限 3 个会话：1-3 落第一个容器，4-6 分配到第二个容器。
        self.assertEqual({s.index for s in slots[:3]}, {slots[0].index})
        self.assertEqual({s.index for s in slots[3:]}, {slots[3].index})
        self.assertNotEqual(slots[0].index, slots[3].index)
        self.assertEqual(len(slots[2].sessions), 3)
        self.assertEqual(len(slots[5].sessions), 3)

    async def test_session_limit_zero_is_unlimited(self) -> None:
        slots = []
        for i in range(1, 7):
            slots.append(
                await self.pool.acquire(
                    agent="agent-1",
                    user="alice",
                    session=f"s{i}",
                    session_limit=0,
                )
            )
        self.assertEqual({s.index for s in slots}, {0})
        self.assertEqual(len(slots[-1].sessions), 6)

    async def test_session_limit_spill_requires_scene_quota(self) -> None:
        for i in range(1, 4):
            await self.pool.acquire(
                agent="agent-1",
                user="alice",
                session=f"s{i}",
                quota=1,
                session_limit=3,
            )
        with self.assertRaises(SlotCapacityError):
            await self.pool.acquire(
                agent="agent-1",
                user="alice",
                session="s4",
                quota=1,
                session_limit=3,
            )

    async def test_same_user_different_owner_uses_different_slot(self) -> None:
        s1 = await self.pool.acquire(
            agent="agent-1", user="alice", session="s1"
        )
        s2 = await self.pool.acquire(
            agent="agent-2", user="alice", session="s2"
        )
        self.assertNotEqual(s1.index, s2.index)

    async def test_owner_quota_caps_container_count(self) -> None:
        # owner=agent-1 配额 1：alice 占一个后，bob 同为 agent-1 被拒。
        await self.pool.acquire(
            agent="agent-1", user="alice", session="s1", quota=1
        )
        with self.assertRaises(SlotCapacityError):
            await self.pool.acquire(
                agent="agent-1", user="bob", session="s2", quota=1
            )
        # 另一 owner 不受影响
        s3 = await self.pool.acquire(
            agent="agent-2", user="carol", session="s3", quota=1
        )
        self.assertEqual(s3.owner, "agent-2")

    async def test_cross_user_uses_different_slot(self) -> None:
        s1 = await self.pool.acquire(
            agent="agent-1", user="alice", session="s1"
        )
        s2 = await self.pool.acquire(
            agent="agent-1", user="bob", session="s2"
        )
        self.assertNotEqual(s1.index, s2.index)

    async def test_capacity_error_when_all_slots_busy(self) -> None:
        await self.pool.acquire(agent="a", user="alice", session="s1")
        await self.pool.acquire(agent="a", user="bob", session="s2")
        with self.assertRaises(SlotCapacityError):
            await self.pool.acquire(agent="a", user="carol", session="s3")

    async def test_stage_out_and_restore(self) -> None:
        slot = await self.pool.acquire(
            agent="agent-1", user="alice", session="s1"
        )
        workdir = self.root / "work" / f"slot-{slot.index}" / "sessions" / "s1"
        (workdir / "outputs").mkdir(parents=True, exist_ok=True)
        (workdir / "outputs" / "result.txt").write_bytes(b"artifact")

        await self.pool.release(session="s1")
        key = self._key("agent-1", "alice", "s1")
        self.assertEqual(
            await self.archive.get(key, "outputs/result.txt"), b"artifact"
        )
        # 归还后槽位空闲，会话子树已清空（槽位目录本身作为挂载源保留）
        self.assertEqual(slot.state, SlotState.IDLE)
        self.assertFalse(
            (
                self.root / "work" / f"slot-{slot.index}" / "sessions"
            ).exists()
        )

        # 再次激活同一会话，从归档恢复
        slot2 = await self.pool.acquire(
            agent="agent-1", user="alice", session="s1"
        )
        restored = (
            self.root
            / "work"
            / f"slot-{slot2.index}"
            / "sessions"
            / "s1"
            / "outputs"
            / "result.txt"
        )
        self.assertEqual(restored.read_bytes(), b"artifact")

    async def test_cross_user_reclaim_clears_before_reuse(self) -> None:
        slot = await self.pool.acquire(
            agent="agent-1", user="alice", session="s1"
        )
        workdir = self.root / "work" / f"slot-{slot.index}" / "sessions" / "s1"
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "secret.txt").write_bytes(b"alice-private")

        self.clock.advance(200.0)  # 超过粘滞窗口
        # 只有一个槽位时空闲槽被占用，故用 slots=1 验证超时归还
        pool1 = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work1",
            sticky_idle_ttl=100.0,
            clock=self.clock,
        )
        s = await pool1.acquire(agent="a", user="alice", session="s1")
        d = self.root / "work1" / f"slot-{s.index}" / "sessions" / "s1"
        d.mkdir(parents=True, exist_ok=True)
        (d / "secret.txt").write_bytes(b"private")
        await pool1.release(session="s1")  # 关闭会话立即归还
        self.assertEqual(s.state, SlotState.IDLE)
        self.assertFalse(
            (
                self.root / "work1" / f"slot-{s.index}" / "sessions"
            ).exists()
        )

        # 另一个用户接管同一槽位，看不到前一用户文件
        s2 = await pool1.acquire(agent="a", user="bob", session="s2")
        self.assertEqual(s2.index, s.index)
        self.assertFalse(
            (
                self.root
                / "work1"
                / f"slot-{s2.index}"
                / "sessions"
                / "s2"
                / "secret.txt"
            ).exists()
        )

    async def test_reclaim_failure_marks_degraded(self) -> None:
        async def failing_clear(index: int) -> None:
            raise RuntimeError("stop agent failed")

        pool = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work2",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            on_before_clear=failing_clear,
        )
        s = await pool.acquire(agent="a", user="alice", session="s1")
        with self.assertRaises(SlotReclaimError):
            await pool.release(session="s1")
        self.assertEqual(s.state, SlotState.DEGRADED)

        await pool.rebuild(s.index)
        self.assertEqual(s.state, SlotState.IDLE)

    async def test_sweep_reclaims_idle_slot(self) -> None:
        s = await self.pool.acquire(
            agent="agent-1", user="alice", session="s1"
        )
        self.clock.advance(200.0)
        count = await self.pool.sweep()
        self.assertEqual(count, 1)
        self.assertEqual(s.state, SlotState.IDLE)

    async def test_stage_out_commits_complete_snapshot(self) -> None:
        pool = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work-snapshot",
            sticky_idle_ttl=100.0,
            clock=self.clock,
        )
        key = self._key("agent-1", "alice", "s1")
        await self.archive.put(key, "outputs/stale.txt", b"stale")
        await self.archive.put(key, "outputs/a.txt", b"old-a")
        await pool.acquire(
            agent="agent-1", user="alice", session="s1"
        )
        workdir = (
            self.root
            / "work-snapshot"
            / "slot-0"
            / "sessions"
            / "s1"
        )
        (workdir / "outputs" / "stale.txt").unlink()
        (workdir / "outputs" / "a.txt").write_bytes(b"new-a")
        (workdir / "outputs" / "b.txt").write_bytes(b"new-b")

        await pool.release(session="s1")
        self.assertEqual(
            await self.archive.list(key),
            ["outputs/a.txt", "outputs/b.txt"],
        )
        self.assertIsNone(
            await self.archive.get(key, "outputs/stale.txt")
        )
        self.assertEqual(
            await self.archive.get(key, "outputs/a.txt"), b"new-a"
        )

    async def test_stage_out_failure_keeps_previous_committed_archive(
        self,
    ) -> None:
        class _FailingWriter:
            def __init__(self, inner, fail_rel: str) -> None:
                self._inner = inner
                self._fail_rel = fail_rel

            async def put(self, rel_path: str, data: bytes) -> None:
                if rel_path == self._fail_rel:
                    raise RuntimeError("archive write failed")
                await self._inner.put(rel_path, data)

            async def commit(self) -> None:
                await self._inner.commit()

            async def abort(self) -> None:
                await self._inner.abort()

        class _FailingArchive(LocalDirArchiveStore):
            async def begin_write(self, key: str):
                inner = await super().begin_write(key)
                return _FailingWriter(inner, "outputs/b.txt")

        archive = _FailingArchive(self.root / "archive-fail")
        pool = SlotPool(
            slots=1,
            archive=archive,
            workdir_root=self.root / "work-fail",
            sticky_idle_ttl=100.0,
            clock=self.clock,
        )
        key = self._key("agent-1", "alice", "s1")
        await archive.put(key, "outputs/old.txt", b"old")
        await pool.acquire(
            agent="agent-1", user="alice", session="s1"
        )
        workdir = (
            self.root / "work-fail" / "slot-0" / "sessions" / "s1"
        )
        (workdir / "outputs" / "a.txt").write_bytes(b"new-a")
        (workdir / "outputs" / "b.txt").write_bytes(b"new-b")

        with self.assertRaises(SlotReclaimError):
            await pool.release(session="s1")
        snap = (await pool.snapshot())[0]
        self.assertEqual(snap["state"], SlotState.DEGRADED)
        self.assertEqual(await archive.list(key), ["outputs/old.txt"])
        self.assertEqual(
            await archive.get(key, "outputs/old.txt"), b"old"
        )
        self.assertIsNone(await archive.get(key, "outputs/a.txt"))

    async def test_rollback_session_releases_slot_without_degrade(self) -> None:
        slot = await self.pool.acquire(
            agent="a", user="alice", session="s1"
        )
        before = (await self.pool.snapshot())[slot.index]["generation"]
        await self.pool.rollback_session("s1")
        self.assertIsNone(await self.pool.session_slot("s1"))
        snap = (await self.pool.snapshot())[slot.index]
        self.assertEqual(snap["state"], SlotState.IDLE)
        self.assertEqual(snap["generation"], before + 1)

    async def test_rollback_session_degrades_when_clear_fails_and_rebuild_cleans_meta(
        self,
    ) -> None:
        failing = True

        async def maybe_fail_clear(index: int, session: str) -> None:
            if failing:
                raise RuntimeError("clear failed")

        pool = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work3",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            on_clear_session=maybe_fail_clear,
        )
        await pool.acquire(agent="a", user="alice", session="s1")
        await pool.rollback_session("s1")
        snap = (await pool.snapshot())[0]
        self.assertEqual(snap["state"], SlotState.DEGRADED)
        self.assertEqual(snap["sessions"], ["s1"])
        self.assertIsNotNone(await pool.session_meta("s1"))

        failing = False
        await pool.rebuild(0)
        snap = (await pool.snapshot())[0]
        self.assertEqual(snap["state"], SlotState.IDLE)
        self.assertEqual(snap["sessions"], [])
        self.assertIsNone(await pool.session_meta("s1"))

    async def test_release_raises_when_finish_commit_rejected(self) -> None:
        from bocomadp.adapters.bocomagent.session_slot.slot_ledger import (
            MemorySlotLedger,
        )

        class _LostLockLedger(MemorySlotLedger):
            async def finish_session_release(
                self, session, index, *, token, success
            ):
                if success:
                    return False
                return await super().finish_session_release(
                    session, index, token=token, success=success
                )

        ledger = _LostLockLedger(slots=1, clock=self.clock)
        pool = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work4",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            ledger=ledger,
        )
        await pool.acquire(agent="a", user="alice", session="s1")
        with self.assertRaises(SlotReclaimError) as ctx:
            await pool.release(session="s1")
        self.assertIn("提交失败", str(ctx.exception))

    async def test_stage_in_failure_rolls_back_slot(self) -> None:
        class _FailingArchive(LocalDirArchiveStore):
            async def list(self, key: str) -> list[str]:
                raise RuntimeError("archive unavailable")

        archive = _FailingArchive(self.root / "archive-stagein-fail")
        pool = SlotPool(
            slots=1,
            archive=archive,
            workdir_root=self.root / "work-stagein-fail",
            sticky_idle_ttl=100.0,
            clock=self.clock,
        )
        with self.assertRaises(RuntimeError):
            await pool.acquire(agent="a", user="alice", session="s1")
        snap = (await pool.snapshot())[0]
        self.assertEqual(snap["state"], SlotState.IDLE)
        self.assertIsNone(await pool.session_slot("s1"))
        metrics = await pool.metrics()
        self.assertEqual(metrics["acquire_failed"], 1)
        self.assertEqual(metrics["rollback_total"], 1)

    async def test_metrics_track_operations_and_slot_states(self) -> None:
        self.assertTrue(await self.pool.health_check())
        self.assertTrue(await self.pool.claim_prewarm("prewarm-tok", 5.0))
        self.assertTrue(await self.pool.renew_prewarm("prewarm-tok", 5.0))
        self.assertTrue(await self.pool.finish_prewarm("prewarm-tok"))
        before = await self.pool.metrics()
        self.assertEqual(before["slots_idle"], 2)
        self.assertEqual(before["acquire_total"], 0)
        self.assertEqual(before["release_total"], 0)

        await self.pool.acquire(
            agent="agent-1", user="alice", session="s1", quota=1
        )
        with self.assertRaises(SlotCapacityError):
            await self.pool.acquire(
                agent="agent-1", user="bob", session="s2", quota=1
            )
        after_acquire = await self.pool.metrics()
        self.assertEqual(after_acquire["acquire_total"], 2)
        self.assertEqual(after_acquire["acquire_failed"], 1)
        self.assertEqual(after_acquire["slots_busy"], 1)
        self.assertEqual(after_acquire["slots_idle"], 1)

        await self.pool.release(session="s1")
        after_release = await self.pool.metrics()
        self.assertEqual(after_release["release_total"], 1)
        self.assertEqual(after_release["slots_idle"], 2)
        self.assertEqual(after_release["slots_busy"], 0)

    async def test_operation_lock_renews_during_long_stage_out(self) -> None:
        from bocomadp.adapters.bocomagent.session_slot.slot_ledger import (
            MemorySlotLedger,
        )

        class _CountingLedger(MemorySlotLedger):
            def __init__(self, **kwargs) -> None:
                super().__init__(**kwargs)
                self.renewals: list[int] = []

            async def renew_operation_lock(self, index, *, token, ttl):
                self.renewals.append(index)
                return await super().renew_operation_lock(
                    index, token=token, ttl=ttl
                )

        async def slow_stage_out(
            index: int, session: str, agent: str, user: str
        ) -> None:
            await asyncio.sleep(0.25)

        ledger = _CountingLedger(slots=1, clock=self.clock)
        pool = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work5",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            on_stage_out=slow_stage_out,
            ledger=ledger,
            lock_ttl=0.15,
        )
        await pool.acquire(agent="a", user="alice", session="s1")
        await pool.release(session="s1")
        self.assertGreaterEqual(len(ledger.renewals), 1)

    async def test_release_lock_contention_raises_and_keeps_binding(
        self,
    ) -> None:
        from bocomadp.adapters.bocomagent.session_slot.slot_ledger import (
            MemorySlotLedger,
        )

        class _LockedLedger(MemorySlotLedger):
            async def claim_session_release(
                self, session, *, token, lock_ttl
            ):
                return None

        ledger = _LockedLedger(slots=1, clock=self.clock)
        pool = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work-lock",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            ledger=ledger,
        )
        await pool.acquire(agent="a", user="alice", session="s1")
        with self.assertRaises(SlotReclaimError):
            await pool.release(session="s1")
        self.assertIsNotNone(await pool.session_meta("s1"))
        self.assertEqual((await pool.metrics())["release_failed"], 1)

    async def test_rollback_session_without_clear_skips_hook(self) -> None:
        cleared: list[tuple[int, str]] = []

        async def on_clear(index: int, session: str) -> None:
            cleared.append((index, session))
            raise RuntimeError("should not clear on acquire failure")

        pool = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work-rollback",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            on_clear_session=on_clear,
        )
        await pool.acquire(agent="a", user="alice", session="s1")
        await pool.rollback_session("s1", clear_files=False)
        self.assertEqual(cleared, [])
        snap = (await pool.snapshot())[0]
        self.assertEqual(snap["state"], SlotState.IDLE)
        self.assertIsNone(await pool.session_meta("s1"))

    async def test_acquire_rebuilds_degraded_slot_holding_session(self) -> None:
        fail = True

        async def maybe_clear(index: int, session: str) -> None:
            if fail:
                raise RuntimeError("clear failed")

        pool = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work-degraded",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            on_clear_session=maybe_clear,
        )
        await pool.acquire(agent="a", user="alice", session="s1")
        await pool.rollback_session("s1")
        self.assertEqual(
            (await pool.snapshot())[0]["state"], SlotState.DEGRADED
        )
        # 降级槽位归还请求不得抛出锁竞争错误，也不得提前丢失会话元数据。
        await pool.release(session="s1")
        self.assertIsNotNone(await pool.session_meta("s1"))

        fail = False
        slot = await pool.acquire(agent="a", user="alice", session="s1")
        self.assertEqual(slot.index, 0)
        snap = (await pool.snapshot())[0]
        self.assertEqual(snap["state"], SlotState.BUSY)
        self.assertEqual(snap["sessions"], ["s1"])
        self.assertIsNotNone(await pool.session_meta("s1"))


if __name__ == "__main__":
    unittest.main()
