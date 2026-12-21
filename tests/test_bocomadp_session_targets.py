"""会话运行目标绑定服务测试（InMemory 仓储）。"""

from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

from bocomadp.adapters.bocomagent.concurrency import session_targets as st
from bocomadp.products.store import InMemoryProductRepository


class SessionTargetsTests(unittest.TestCase):
    def setUp(self) -> None:
        st.invalidate_cache()

    def tearDown(self) -> None:
        st.invalidate_cache()

    def test_bind_resolve_update_clear(self) -> None:
        repo = InMemoryProductRepository()

        async def run():
            with patch(
                "bocomadp.products.store.get_product_repository",
                return_value=repo,
            ):
                bound = await st.bind_session_target(
                    user_id="alice",
                    session_id="s1",
                    target_type="orchestration",
                    target_code="INTENT.DEAL",
                )
                resolved = await st.resolve_session_target("s1")
                await st.bind_session_target(
                    user_id="alice",
                    session_id="s1",
                    target_type="agent",
                    target_code="agent-1",
                )
                updated = await st.resolve_session_target("s1")
                await st.clear_session_target("s1")
                cleared = await st.resolve_session_target("s1")
                return bound, resolved, updated, cleared

        bound, resolved, updated, cleared = asyncio.run(run())
        self.assertEqual(bound, ("orchestration", "INTENT.DEAL"))
        self.assertEqual(resolved, ("orchestration", "INTENT.DEAL"))
        self.assertEqual(updated, ("agent", "agent-1"))
        self.assertIsNone(cleared)
        self.assertEqual(len(repo._data["session_targets"]), 0)

    def test_resolve_missing_returns_none(self) -> None:
        repo = InMemoryProductRepository()

        async def run():
            with patch(
                "bocomadp.products.store.get_product_repository",
                return_value=repo,
            ):
                return await st.resolve_session_target("missing")

        self.assertIsNone(asyncio.run(run()))

    def test_bind_rejects_invalid_target(self) -> None:
        async def run():
            await st.bind_session_target(
                user_id="alice",
                session_id="s1",
                target_type="scene",
                target_code="x",
            )

        with self.assertRaisesRegex(ValueError, "未知并发目标类型"):
            asyncio.run(run())

    def test_pool_affinity_persisted_and_resolved(self) -> None:
        repo = InMemoryProductRepository()

        async def run():
            with patch(
                "bocomadp.products.store.get_product_repository",
                return_value=repo,
            ):
                await st.bind_session_target(
                    user_id="alice",
                    session_id="s1",
                    target_type="agent",
                    target_code="draft",
                    pool_class=st.POOL_CLASS_DEBUG,
                    pool_owner="debug:alice",
                )
                st.invalidate_cache("s1")
                return (
                    await st.resolve_pool_class("s1"),
                    await st.resolve_pool_owner("s1"),
                )

        pool_class, pool_owner = asyncio.run(run())
        self.assertEqual(pool_class, st.POOL_CLASS_DEBUG)
        self.assertEqual(pool_owner, "debug:alice")

    def test_missing_pool_owner_falls_back_to_business(self) -> None:
        repo = InMemoryProductRepository()

        async def run():
            with patch(
                "bocomadp.products.store.get_product_repository",
                return_value=repo,
            ):
                await st.bind_session_target(
                    user_id="alice",
                    session_id="s1",
                    target_type="agent",
                    target_code="legacy",
                )
                st.invalidate_cache("s1")
                return (
                    await st.resolve_pool_class("s1"),
                    await st.resolve_pool_owner("s1"),
                )

        pool_class, pool_owner = asyncio.run(run())
        self.assertEqual(pool_class, st.POOL_CLASS_BUSINESS)
        self.assertEqual(pool_owner, "")


if __name__ == "__main__":
    unittest.main()
