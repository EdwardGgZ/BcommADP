"""槽位粘滞与归还复用管理器测试（研究原型）。"""

from __future__ import annotations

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


if __name__ == "__main__":
    unittest.main()
