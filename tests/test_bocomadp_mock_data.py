"""非生产 mock 身份与业务样例种子测试。"""

from __future__ import annotations

import asyncio
import os
import unittest
from typing import Any
from unittest.mock import patch

from bocomadp.products import identity, mock_data
from bocomadp.products import store as product_store
from bocomadp.products.store import InMemoryProductRepository


class MockDataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = InMemoryProductRepository()
        self.patches = [
            patch.object(identity, "get_product_repository", return_value=self.repo),
            patch.object(mock_data, "get_product_repository", return_value=self.repo),
            patch.object(product_store, "get_product_repository", return_value=self.repo),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self) -> None:
        for item in self.patches:
            item.stop()

    def _run(self, scenario: Any) -> Any:
        async def run() -> Any:
            with patch.dict(
                os.environ,
                {"ENV": "sit", "ADP_SEED_MOCK_DATA": "true"},
                clear=False,
            ):
                return await scenario()

        return asyncio.run(run())

    def test_identities_get_distinct_roles(self) -> None:
        async def scenario() -> dict[str, list[str]]:
            await mock_data.ensure_mock_identities()
            return {
                item["login_name"]: await identity.user_roles(item["user_code"])
                for item in mock_data.MOCK_IDENTITIES
            }

        roles = self._run(scenario)
        self.assertIn(identity.ROLE_ADMIN, roles["zhenggong"])
        self.assertEqual(roles["lisi"], [identity.ROLE_REVIEWER])
        self.assertEqual(roles["wangwu"], ["user"])
        self.assertEqual(roles["zhaoliu"], ["user"])
        self.assertEqual(roles["sunqi"], ["user"])

    def test_reseed_keeps_manual_role_changes(self) -> None:
        async def scenario() -> list[str]:
            await mock_data.ensure_mock_identities()
            await identity._set_role(
                "7654322", identity.ROLE_REVIEWER, add=False
            )
            await mock_data.ensure_mock_identities()
            return await identity.user_roles("7654322")

        self.assertEqual(self._run(scenario), ["user"])

    def test_production_never_seeds(self) -> None:
        async def scenario() -> tuple[int, int]:
            with patch.dict(os.environ, {"ENV": "prd"}, clear=False):
                return await mock_data.ensure_mock_data()

        self.assertEqual(self._run(scenario), (0, 0))
        self.assertEqual(asyncio.run(self.repo.list("users")), [])

    def test_business_samples_are_idempotent(self) -> None:
        async def scenario() -> tuple[int, int]:
            first = await mock_data.ensure_mock_business_data()
            second = await mock_data.ensure_mock_business_data()
            return first, second

        first, second = self._run(scenario)
        self.assertGreater(first, 0)
        self.assertEqual(second, 0)
        markets = asyncio.run(self.repo.list("market_agents"))
        self.assertEqual(len(markets), 3)
        self.assertTrue(
            any(
                (record.get("payload") or {}).get("featured")
                for record in markets
            )
        )
