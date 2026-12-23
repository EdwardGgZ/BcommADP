"""槽位账本双实现与多副本共享行为测试。"""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bocomadp.adapters.bocomagent.session_slot.session_archive import (
    LocalDirArchiveStore,
    archive_key,
)
from bocomadp.adapters.bocomagent.session_slot.session_slot_workspace import (
    SessionSlotConfig,
    SessionSlotWorkspace,
)
from bocomadp.adapters.bocomagent.session_slot.slot_ledger import (
    MemorySlotLedger,
    RedisSlotLedger,
    SlotState,
)
from bocomadp.adapters.bocomagent.session_slot.slot_pool import (
    SlotCapacityError,
    SlotPool,
    SlotReclaimError,
)

try:  # pragma: no cover - 依赖测试环境安装 fakeredis
    import fakeredis
    import fakeredis.aioredis as fake_async_redis
except ImportError:  # pragma: no cover
    fakeredis = None
    fake_async_redis = None


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@unittest.skipIf(fakeredis is None, "fakeredis 不可用")
class RedisSlotLedgerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.server = fakeredis.FakeServer()
        self.clients = []
        self.clock = _Clock()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.archive = LocalDirArchiveStore(self.root / "archive")

    def tearDown(self) -> None:
        for client in self.clients:
            asyncio.get_event_loop().run_until_complete(client.aclose())
        self.tmp.cleanup()

    def _client(self):
        client = fake_async_redis.FakeRedis(
            server=self.server, decode_responses=True
        )
        self.clients.append(client)
        return client

    def _ledger(self, *, slots: int = 2, tenant: str = "t1"):
        return RedisSlotLedger(
            slots=slots,
            tenant=tenant,
            clock=self.clock,
            client=self._client(),
        )

    async def test_two_clients_share_slot_state_and_session_meta(self) -> None:
        a = self._ledger(slots=2)
        b = self._ledger(slots=2)
        o1 = await a.acquire(
            owner="agent-1",
            agent="agent-1",
            user="alice",
            session="s1",
            workspace_id="ws-1",
            quota=0,
            sticky_ttl=100.0,
        )
        self.assertEqual(o1.status, "ok")
        self.assertEqual(o1.slot.index, 0)
        snap = await b.snapshot()
        self.assertEqual(snap[0]["state"], "busy")
        self.assertEqual(snap[0]["owner_user"], "alice")

        # 另一副本仍能命中同一会话，不再新占槽位
        same = await b.acquire(
            owner="agent-1",
            agent="agent-1",
            user="alice",
            session="s1",
            workspace_id="ws-1",
            quota=0,
            sticky_ttl=100.0,
        )
        self.assertEqual(same.status, "ok")
        self.assertEqual(same.slot.index, 0)
        meta = await b.session_meta("s1")
        self.assertEqual(
            meta,
            {
                "slot": 0,
                "owner": "agent-1",
                "agent": "agent-1",
                "user": "alice",
                "workspace_id": "ws-1",
            },
        )

    async def test_quota_enforced_across_clients(self) -> None:
        a = self._ledger(slots=3)
        b = self._ledger(slots=3)
        await a.acquire(
            owner="agent-1",
            agent="agent-1",
            user="alice",
            session="s1",
            workspace_id="w1",
            quota=1,
            sticky_ttl=100.0,
        )
        blocked = await b.acquire(
            owner="agent-1",
            agent="agent-1",
            user="bob",
            session="s2",
            workspace_id="w2",
            quota=1,
            sticky_ttl=100.0,
        )
        self.assertEqual(blocked.status, "quota")
        other = await b.acquire(
            owner="agent-2",
            agent="agent-2",
            user="carol",
            session="s3",
            workspace_id="w3",
            quota=1,
            sticky_ttl=100.0,
        )
        self.assertEqual(other.status, "ok")

    async def test_release_lock_blocks_duplicate_claim_and_finish(self) -> None:
        a = self._ledger(slots=1)
        b = self._ledger(slots=1)
        await a.acquire(
            owner="agent-1",
            agent="agent-1",
            user="alice",
            session="s1",
            workspace_id="w1",
            quota=0,
            sticky_ttl=100.0,
        )
        claimed = await b.claim_session_release(
            "s1", token="tok-b", lock_ttl=10.0
        )
        self.assertIsNotNone(claimed)
        self.assertIsNone(
            await a.claim_session_release(
                "s1", token="tok-a", lock_ttl=10.0
            )
        )
        # 槽位锁定期间不能被新用户分配
        blocked = await a.acquire(
            owner="agent-1",
            agent="agent-1",
            user="bob",
            session="s2",
            workspace_id="w2",
            quota=0,
            sticky_ttl=100.0,
        )
        self.assertEqual(blocked.status, "capacity")
        self.assertFalse(
            await a.finish_session_release(
                "s1", 0, token="tok-a", success=True
            )
        )
        self.assertTrue(
            await a.finish_session_release(
                "s1", 0, token="tok-b", success=True
            )
        )
        snap = await b.snapshot()
        self.assertEqual(snap[0]["state"], "idle")
        self.assertIsNone(await a.session_meta("s1"))

    async def test_two_replicas_release_and_reuse_slot(self) -> None:
        ledger_a = self._ledger(slots=1)
        ledger_b = self._ledger(slots=1)
        pool_a = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            ledger=ledger_a,
        )
        pool_b = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            ledger=ledger_b,
        )
        slot = await pool_a.acquire(
            agent="agent-1", user="alice", session="s1"
        )
        workdir = (
            self.root / "work" / f"slot-{slot.index}" / "sessions" / "s1"
        )
        (workdir / "outputs").mkdir(parents=True)
        (workdir / "outputs" / "result.txt").write_bytes(b"artifact")

        # 会话关闭请求落到副本 B（本地没有 s1 文件缓存，账本仍有槽位记录）
        await pool_b.release(session="s1")
        self.assertEqual((await pool_a.snapshot())[0]["state"], "idle")
        key = archive_key(
            tenant="default", agent="agent-1", user="alice", session="s1"
        )
        self.assertEqual(
            await self.archive.get(key, "outputs/result.txt"), b"artifact"
        )

        slot2 = await pool_b.acquire(
            agent="agent-1", user="bob", session="s2"
        )
        self.assertEqual(slot2.index, slot.index)
        self.assertFalse(
            (
                self.root
                / "work"
                / f"slot-{slot2.index}"
                / "sessions"
                / "s2"
                / "secret.txt"
            ).exists()
        )

    async def test_concurrent_sweep_reclaims_once(self) -> None:
        ledger_a = self._ledger(slots=1)
        ledger_b = self._ledger(slots=1)
        pool_a = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            ledger=ledger_a,
        )
        pool_b = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            ledger=ledger_b,
        )
        await pool_a.acquire(agent="agent-1", user="alice", session="s1")
        self.clock.advance(200.0)
        counts = await asyncio.gather(pool_a.sweep(), pool_b.sweep())
        self.assertEqual(sum(counts), 1)
        self.assertEqual((await pool_a.snapshot())[0]["state"], "idle")

    async def test_touch_prevents_sweep_reclaim(self) -> None:
        ledger = self._ledger(slots=1)
        pool = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            ledger=ledger,
        )
        await pool.acquire(agent="agent-1", user="alice", session="s1")
        self.clock.advance(150.0)
        self.assertTrue(await pool.touch_session("s1"))
        self.clock.advance(60.0)
        self.assertEqual(await pool.sweep(), 0)
        self.assertEqual((await pool.snapshot())[0]["state"], "busy")
        self.clock.advance(50.0)
        self.assertEqual(await pool.sweep(), 1)

    async def test_reclaim_failure_marks_degraded_across_replicas(self) -> None:
        async def failing_clear(index: int) -> None:
            raise RuntimeError("stop agent failed")

        ledger_a = self._ledger(slots=1)
        ledger_b = self._ledger(slots=1)
        pool_a = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            ledger=ledger_a,
            on_before_clear=failing_clear,
        )
        pool_b = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            ledger=ledger_b,
        )
        await pool_a.acquire(agent="agent-1", user="alice", session="s1")
        self.clock.advance(200.0)
        self.assertEqual(await pool_a.sweep(), 0)
        self.assertEqual(
            (await pool_b.snapshot())[0]["state"],
            SlotState.DEGRADED.value,
        )
        await pool_b.rebuild(0)
        self.assertEqual(
            (await pool_a.snapshot())[0]["state"], SlotState.IDLE.value
        )

    async def test_prewarm_lease_shared_across_clients(self) -> None:
        a = self._ledger(slots=1)
        b = self._ledger(slots=1)
        self.assertTrue(await a.claim_prewarm("tok-a", 10.0))
        self.assertFalse(await b.claim_prewarm("tok-b", 10.0))
        await a.finish_prewarm("tok-a")
        self.assertTrue(await b.claim_prewarm("tok-b", 10.0))

    async def test_cross_replica_workspace_resolves_ledger_meta(self) -> None:
        seen: list[tuple] = []

        class _Ws:
            def __init__(self, workdir: str) -> None:
                self.workdir = workdir

        class _Manager:
            async def get_workspace(
                self,
                user_id,
                agent_id,
                session_id,
                workspace_id=None,
                *,
                physical_owner=None,
                workspace_root=None,
            ):
                seen.append(
                    (
                        user_id,
                        agent_id,
                        session_id,
                        workspace_id,
                        physical_owner,
                    )
                )
                return _Ws(str(Path(workspace_root) / "sessions" / session_id))

        config = SessionSlotConfig(
            enabled=True,
            slots=1,
            idle_ttl=100.0,
            tenant="default",
            workdir_root=str(self.root / "work"),
            archive_backend="local",
            archive_root=str(self.root / "archive"),
            ledger_backend="memory",
        )
        # 两个账本需共享同一状态，复用 Redis 账本场景
        redis_a = self._ledger(slots=1)
        redis_b = self._ledger(slots=1)
        manager = _Manager()
        pool_a = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            ledger=redis_a,
        )
        pool_b = SlotPool(
            slots=1,
            archive=self.archive,
            workdir_root=self.root / "work",
            sticky_idle_ttl=100.0,
            clock=self.clock,
            ledger=redis_b,
        )
        ws_a = SessionSlotWorkspace(
            config=config, manager=manager, archive=self.archive, pool=pool_a
        )
        ws_b = SessionSlotWorkspace(
            config=config, manager=manager, archive=self.archive, pool=pool_b
        )
        work = await ws_a.get_workspace(
            user_id="alice",
            agent="agent-1",
            session_id="s1",
            workspace_id="ws-1",
        )
        target = Path(work.workdir) / "outputs"
        target.mkdir(parents=True)
        (target / "a.txt").write_bytes(b"cross")
        await ws_b.release_session("s1")
        # ws_b 本地没有 s1 meta，必须从账本恢复元数据并传回 manager
        self.assertTrue(
            any(call[3] == "ws-1" and call[4] == "session-slot:0" for call in seen)
        )
        key = archive_key(
            tenant="default", agent="agent-1", user="alice", session="s1"
        )
        self.assertEqual(
            await self.archive.get(key, "outputs/a.txt"), b"cross"
        )
        await ws_a.close()
        await ws_b.close()


if __name__ == "__main__":
    unittest.main()
