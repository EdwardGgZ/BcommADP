"""工作区池大小解析测试：调试池独立默认上限。"""

from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from bocomadp.adapters.bocomagent.workspace.workspace_pool import (
    PoolSizeResolver,
    physical_owner_key,
)


class _FailingRedis:
    async def hget(self, *args, **kwargs):
        raise RuntimeError("redis unavailable")


class _RuntimeRedis:
    def __init__(self, hashes):
        self._hashes = hashes

    async def hget(self, key, field):
        return self._hashes.get(key, {}).get(field)


class PoolSizeResolverTests(unittest.TestCase):
    def test_debug_owner_uses_debug_default_when_redis_unavailable(self) -> None:
        resolver = PoolSizeResolver(1, debug_default=3)

        async def run():
            with patch.object(
                resolver, "_redis", new=AsyncMock(return_value=_FailingRedis())
            ):
                return await resolver.get("debug:alice")

        self.assertEqual(asyncio.run(run()), 3)

    def test_business_owner_uses_business_default(self) -> None:
        resolver = PoolSizeResolver(1, debug_default=3)

        async def run():
            with patch.object(
                resolver, "_redis", new=AsyncMock(return_value=_FailingRedis())
            ):
                return await resolver.get("prod-agent")

        self.assertEqual(asyncio.run(run()), 1)

    def test_debug_owner_reads_ops_debug_pool_setting(self) -> None:
        resolver = PoolSizeResolver(1, debug_default=2)
        redis = _RuntimeRedis(
            {
                "agentscope:chat_concurrency:global": {
                    "debug_pool_max_active_pods": 7
                }
            }
        )

        async def run():
            with patch.object(resolver, "_redis", new=AsyncMock(return_value=redis)):
                return await resolver.get("debug:alice")

        self.assertEqual(asyncio.run(run()), 7)

    def test_debug_owner_without_debug_default_uses_business_default(self) -> None:
        resolver = PoolSizeResolver(2)

        async def run():
            with patch.object(
                resolver, "_redis", new=AsyncMock(return_value=_FailingRedis())
            ):
                return await resolver.get("debug:alice")

        self.assertEqual(asyncio.run(run()), 2)


class PhysicalOwnerKeyTests(unittest.TestCase):
    def test_same_user_same_agent_is_stable(self) -> None:
        self.assertEqual(
            physical_owner_key("alice", "agent-1"),
            physical_owner_key("alice", "agent-1"),
        )

    def test_different_users_same_agent_are_isolated(self) -> None:
        self.assertNotEqual(
            physical_owner_key("alice", "agent-1"),
            physical_owner_key("bob", "agent-1"),
        )

    def test_same_user_different_agent_are_isolated(self) -> None:
        self.assertNotEqual(
            physical_owner_key("alice", "agent-1"),
            physical_owner_key("alice", "agent-2"),
        )

    def test_empty_user_falls_back_to_anonymous(self) -> None:
        self.assertEqual(
            physical_owner_key("", "agent-1"),
            "anonymous::agent-1",
        )


if __name__ == "__main__":
    unittest.main()
