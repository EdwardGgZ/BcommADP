"""删除智能体时的运行时资源回收：K8s 池 + 并发热层。

覆盖两个真删路径（未上架直删 / 删除审批通过）都收敛到 purge_agent_records，
以及回收失败不阻断删除主流程。
"""

from __future__ import annotations

import asyncio
import unittest
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from identity_support import install_test_identity

from bocomadp.adapters.bocomagent.workspace import workspace_k8s as wk
from bocomadp.products import market as product_market
from bocomadp.products import identity as product_identity
from bocomadp.products.store import InMemoryProductRepository
from bocomadp.storage import InMemoryRepository
from bocomadp.routers import agent as agent_routes
from bocomadp.services.agent_service import AgentService

from test_bocomadp_market import _FakeAgentService, _FakeOrchestrationService


class _Mgr:
    def __init__(self, fail: bool = False) -> None:
        self.cleaned: list[str] = []
        self.fail = fail

    async def cleanup_pool(self, agent_id: str) -> None:
        if self.fail:
            raise RuntimeError("k8s down")
        self.cleaned.append(agent_id)


class CleanupAgentPoolTests(unittest.TestCase):
    def test_no_manager_is_noop(self) -> None:
        with patch.object(wk, "_manager", None):
            asyncio.run(wk.cleanup_agent_pool("agent-1"))

    def test_calls_manager_cleanup_pool(self) -> None:
        mgr = _Mgr()
        with patch.object(wk, "_manager", mgr):
            asyncio.run(wk.cleanup_agent_pool("agent-1"))
        self.assertEqual(mgr.cleaned, ["agent-1"])

    def test_manager_failure_is_swallowed(self) -> None:
        with patch.object(wk, "_manager", _Mgr(fail=True)):
            asyncio.run(wk.cleanup_agent_pool("agent-1"))

    def test_empty_code_is_noop(self) -> None:
        mgr = _Mgr()
        with patch.object(wk, "_manager", mgr):
            asyncio.run(wk.cleanup_agent_pool(""))
        self.assertEqual(mgr.cleaned, [])

    def test_cleanup_orchestration_pool_uses_owner_key(self) -> None:
        mgr = _Mgr()
        with patch.object(wk, "_manager", mgr):
            asyncio.run(wk.cleanup_orchestration_pool("INTENT.DEAL"))
        self.assertEqual(mgr.cleaned, ["orchestration:INTENT.DEAL"])


class _DeleteCleanupBase(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = InMemoryProductRepository()
        self.sdk = _FakeAgentService()
        self.orchestrations = _FakeOrchestrationService(self.sdk)
        self.mgr = _Mgr()
        self._patches = [
            patch.object(product_market, "get_product_repository", return_value=self.repo),
            patch.object(product_identity, "get_product_repository", return_value=self.repo),
            patch(
                "bocomadp.products.store.get_product_repository",
                return_value=self.repo,
            ),
            patch(
                "bocomadp.adapters.bocomagent.concurrency.concurrency_config._redis",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch.object(
                product_market,
                "_version_repository",
                return_value=InMemoryRepository(),
            ),
            patch.object(
                product_market,
                "_version_service",
                return_value=MagicMock(
                    publish_approved=AsyncMock(
                        return_value={"version_no": "v20261202.1"}
                    )
                ),
            ),
            patch.object(product_market, "_service", return_value=self.sdk),
            patch.object(
                product_market, "_orchestration_service", return_value=self.orchestrations
            ),
            patch.object(agent_routes, "_service", return_value=self.sdk),
            patch.object(
                agent_routes, "_orchestration_service", return_value=self.orchestrations
            ),
            patch.object(wk, "_manager", self.mgr),
            patch(
                "bocomadp.adapters.bocomagent.concurrency.concurrency_config.release_runtime",
                new_callable=AsyncMock,
            ),
        ]
        self.mock_release_runtime = self._patches[-1].start()
        for item in self._patches[:-1]:
            item.start()

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()

    def _app(self):
        from fastapi import FastAPI

        app = FastAPI()
        install_test_identity(app)
        app.include_router(product_identity.router)
        app.include_router(product_market.router)
        app.include_router(agent_routes.router)
        return app

    def _call(self, method: str, path: str, **kwargs: Any):
        import httpx

        async def run():
            transport = httpx.ASGITransport(app=self._app())
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                return await client.request(method, path, **kwargs)

        return asyncio.run(run())


class DirectDeleteCleanupTests(_DeleteCleanupBase):
    def test_direct_delete_cleans_pool_and_hot_layers(self) -> None:
        self.sdk.seed("plain_agent")
        resp = self._call(
            "DELETE", "/platform/agents/plain_agent", headers={"X-User-ID": "alice"}
        )
        self.assertEqual(resp.status_code, 204)
        self.assertEqual(self.mgr.cleaned, ["plain_agent"])
        self.mock_release_runtime.assert_awaited_once_with("plain_agent")

    def test_pool_failure_does_not_block_delete(self) -> None:
        self.sdk.seed("plain_agent")
        self.mgr.fail = True
        resp = self._call(
            "DELETE", "/platform/agents/plain_agent", headers={"X-User-ID": "alice"}
        )
        self.assertEqual(resp.status_code, 204)
        self.assertEqual(self.sdk.deleted, ["plain_agent"])

    def test_hot_layer_failure_does_not_block_delete(self) -> None:
        self.sdk.seed("plain_agent")
        self.mock_release_runtime.side_effect = RuntimeError("redis down")
        resp = self._call(
            "DELETE", "/platform/agents/plain_agent", headers={"X-User-ID": "alice"}
        )
        self.assertEqual(resp.status_code, 204)
        self.assertEqual(self.sdk.deleted, ["plain_agent"])
        self.assertEqual(self.mgr.cleaned, ["plain_agent"])


class ApprovedDeleteCleanupTests(_DeleteCleanupBase):
    def test_approved_delete_cleans_pool_and_hot_layers(self) -> None:
        self.sdk.seed("purge_agent")
        # 发布并审批通过，使其进入“已上架”状态
        self.assertEqual(
            self._call(
                "POST",
                "/api/agent/market/purge_agent/publish",
                headers={"X-User-ID": "alice"},
                json={
                    "department": "d",
                    "system_name": "s",
                    "tag": "t",
                    "publish_description": "p",
                },
            ).status_code,
            200,
        )
        self.assertEqual(
            self._call(
                "POST",
                "/api/agent/market/reviews/purge_agent/approve",
                headers={"X-User-ID": "admin"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self._call(
                "DELETE", "/platform/agents/purge_agent", headers={"X-User-ID": "alice"}
            ).status_code,
            204,
        )
        self.assertEqual(
            self._call(
                "POST",
                "/api/agent/market/reviews/purge_agent/approve",
                headers={"X-User-ID": "admin"},
                params={"review_type": "delete"},
            ).status_code,
            200,
        )
        self.assertEqual(self.mgr.cleaned, ["purge_agent"])
        self.mock_release_runtime.assert_awaited_with("purge_agent")


if __name__ == "__main__":
    unittest.main()
