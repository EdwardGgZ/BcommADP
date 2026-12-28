"""工作区池大小解析测试：调试池独立默认上限。"""

from __future__ import annotations

import asyncio
import os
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
                    "debug_containers": 7
                }
            }
        )

        async def run():
            with patch.object(resolver, "_redis", new=AsyncMock(return_value=redis)):
                return await resolver.get("debug")

        self.assertEqual(asyncio.run(run()), 7)

    def test_debug_owner_without_debug_default_uses_business_default(self) -> None:
        resolver = PoolSizeResolver(2)

        async def run():
            with patch.object(
                resolver, "_redis", new=AsyncMock(return_value=_FailingRedis())
            ):
                return await resolver.get("debug:alice")

        self.assertEqual(asyncio.run(run()), 2)

    def test_redis_client_passes_password_when_configured(self) -> None:
        resolver = PoolSizeResolver(
            1,
            redis_host="redis",
            redis_port=6379,
            redis_password="s3cr3t",
        )

        with patch("redis.asyncio.Redis") as redis_cls:
            asyncio.run(resolver._redis())

        redis_cls.assert_called_once()
        kwargs = redis_cls.call_args.kwargs
        self.assertEqual(kwargs["host"], "redis")
        self.assertEqual(kwargs["port"], 6379)
        self.assertEqual(kwargs["password"], "s3cr3t")

    def test_redis_client_omits_password_when_empty(self) -> None:
        resolver = PoolSizeResolver(1, redis_password="")

        with patch("redis.asyncio.Redis") as redis_cls:
            asyncio.run(resolver._redis())

        self.assertIsNone(redis_cls.call_args.kwargs["password"])


class RedisPasswordPropagationTests(unittest.TestCase):
    """REDIS_PASSWORD 从配置到 PoolSizeResolver 的透传链。"""

    def test_configs_read_redis_password(self) -> None:
        from bocomadp.adapters.bocomagent.workspace.local_docker_workspace import (
            LocalDockerConfig,
        )
        from bocomadp.adapters.bocomagent.workspace.workspace_k8s import (
            K8sWorkspaceConfig,
        )

        with patch.dict(os.environ, {"REDIS_PASSWORD": "secret-pass"}):
            self.assertEqual(
                LocalDockerConfig.from_env().redis_password, "secret-pass"
            )
            self.assertEqual(
                K8sWorkspaceConfig.from_env().redis_password, "secret-pass"
            )

    def test_local_docker_manager_forwards_password(self) -> None:
        from bocomadp.adapters.bocomagent.workspace.local_docker_workspace import (
            LocalDockerPoolManager,
        )

        manager = LocalDockerPoolManager(
            image="workspace:local",
            redis_password="secret-pass",
            docker_client=object(),
        )
        self.assertEqual(manager._pool_sizes._redis_password, "secret-pass")

    def test_shared_pvc_manager_forwards_password(self) -> None:
        from bocomadp.adapters.bocomagent.workspace.shared_pvc_workspace import (
            SharedPvcK8sWorkspaceManager,
        )

        manager = SharedPvcK8sWorkspaceManager(
            max_active_pods=5,
            redis_password="secret-pass",
            kubeconfig="/tmp/kubeconfig",
        )
        self.assertEqual(manager._pool_sizes._redis_password, "secret-pass")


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
