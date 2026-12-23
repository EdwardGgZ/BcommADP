"""真实 Redis 槽位账本集成测试（本机无可用 Redis 时自动跳过）。"""

from __future__ import annotations

import asyncio
import os
import socket
import unittest
import uuid

from bocomadp.adapters.bocomagent.session_slot.slot_ledger import (
    RedisSlotLedger,
)


def _redis_config() -> dict | None:
    host = (
        os.getenv("ADP_TEST_REDIS_HOST")
        or os.getenv("REDIS_HOST")
        or "127.0.0.1"
    ).strip()
    port = int(
        os.getenv("ADP_TEST_REDIS_PORT")
        or os.getenv("REDIS_PORT")
        or "6379"
    )
    password = os.getenv("ADP_TEST_REDIS_PASSWORD") or os.getenv(
        "REDIS_PASSWORD", ""
    )
    db = int(os.getenv("ADP_TEST_REDIS_DB") or os.getenv("REDIS_DB") or "0")
    try:
        with socket.create_connection((host, port), timeout=0.2):
            pass
    except OSError:
        return None
    return {
        "host": host,
        "port": port,
        "password": password or "",
        "db": db,
    }


_REDIS_CONFIG = _redis_config()


@unittest.skipIf(
    _REDIS_CONFIG is None,
    "真实 Redis 不可用（设置 ADP_TEST_REDIS_HOST/PORT 后运行）",
)
class RedisSlotLedgerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        assert _REDIS_CONFIG is not None
        self.tenant = f"it-{uuid.uuid4().hex[:10]}"
        self.ledgers: list[RedisSlotLedger] = []

    async def asyncTearDown(self) -> None:
        keys = [
            f"{{bocomadp:session-slot:{self.tenant}}}:slots",
            f"{{bocomadp:session-slot:{self.tenant}}}:sessions",
            f"{{bocomadp:session-slot:{self.tenant}}}:prewarm",
        ]
        for ledger in self.ledgers:
            await ledger.close()
        assert _REDIS_CONFIG is not None
        import redis.asyncio as aioredis

        client = aioredis.Redis(
            host=_REDIS_CONFIG["host"],
            port=_REDIS_CONFIG["port"],
            password=_REDIS_CONFIG["password"] or None,
            db=_REDIS_CONFIG["db"],
            decode_responses=True,
        )
        try:
            await client.delete(*keys)
        finally:
            await client.aclose()

    def _ledger(self, *, slots: int = 2) -> RedisSlotLedger:
        assert _REDIS_CONFIG is not None
        ledger = RedisSlotLedger(
            slots=slots,
            tenant=self.tenant,
            redis_host=_REDIS_CONFIG["host"],
            redis_port=_REDIS_CONFIG["port"],
            redis_password=_REDIS_CONFIG["password"],
            redis_db=_REDIS_CONFIG["db"],
        )
        self.ledgers.append(ledger)
        return ledger

    async def test_shared_state_hash_tag_and_prewarm_lease(self) -> None:
        a = self._ledger(slots=2)
        b = self._ledger(slots=2)
        self.assertTrue(await a.health_check())
        self.assertEqual(a._slots_key.split("}")[0], b._slots_key.split("}")[0])
        self.assertTrue(a._slots_key.startswith("{"))
        acquired = await a.acquire(
            owner="agent-1",
            agent="agent-1",
            user="alice",
            session="s1",
            workspace_id="ws-1",
            quota=0,
            sticky_ttl=100.0,
        )
        self.assertEqual(acquired.status, "ok")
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
        self.assertEqual(same.slot.index, acquired.slot.index)
        meta = await b.session_meta("s1")
        self.assertEqual(meta["workspace_id"], "ws-1")
        self.assertEqual(meta["generation"], 1)
        snap = await b.snapshot()
        self.assertEqual(snap[acquired.slot.index]["state"], "busy")

        self.assertTrue(await a.claim_prewarm("tok-a", 10.0))
        self.assertFalse(await b.claim_prewarm("tok-b", 10.0))
        self.assertTrue(await a.renew_prewarm("tok-a", 10.0))
        self.assertFalse(await b.finish_prewarm("tok-b"))
        self.assertTrue(await b.finish_prewarm("tok-a"))

    async def test_concurrent_acquire_across_replicas_is_atomic(self) -> None:
        a = self._ledger(slots=2)
        b = self._ledger(slots=2)
        out_a, out_b = await asyncio.gather(
            a.acquire(
                owner="agent-1",
                agent="agent-1",
                user="alice",
                session="s1",
                workspace_id="ws-1",
                quota=0,
                sticky_ttl=100.0,
            ),
            b.acquire(
                owner="agent-1",
                agent="agent-1",
                user="bob",
                session="s2",
                workspace_id="ws-2",
                quota=0,
                sticky_ttl=100.0,
            ),
        )
        self.assertEqual(out_a.status, "ok")
        self.assertEqual(out_b.status, "ok")
        self.assertNotEqual(out_a.slot.index, out_b.slot.index)
        snap = await a.snapshot()
        self.assertEqual(sum(1 for s in snap if s["state"] == "busy"), 2)


if __name__ == "__main__":
    unittest.main()
