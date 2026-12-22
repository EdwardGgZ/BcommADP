"""并发限额 HTTP 契约测试：部分更新、字段校验与目标存在性。"""

from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from identity_support import install_test_identity

from bocomadp.products import usage


class ConcurrencyApiTests(unittest.TestCase):
    def _call(self, method: str, path: str, *, json_body=None, target_scene=None):
        import httpx
        from fastapi import FastAPI

        app = FastAPI()
        install_test_identity(app)
        app.include_router(usage.router)

        async def run():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                return await client.request(
                    method, path, json=json_body, headers={"X-User-ID": "admin"}
                )

        with patch.object(
            usage, "require_operator", new=AsyncMock(return_value="operator")
        ), patch.object(
            usage,
            "_require_target_exists",
            new=AsyncMock(return_value=target_scene or "unscoped"),
        ) as require_exists, patch.object(
            usage.concurrency_config,
            "save_concurrency",
            new=AsyncMock(
                return_value={
                    "target_type": "agent",
                    "target_code": "agent-1",
                    "containers": 3,
                    "runtime_synced": True,
                }
            ),
        ) as save:
            response = asyncio.run(run())
        response._mocks = {  # type: ignore[attr-defined]
            "exists": require_exists,
            "save": save,
        }
        return response

    def test_put_partial_payload_passes_only_provided_fields(self) -> None:
        resp = self._call(
            "PUT",
            "/api/concurrency-limits/agent/agent-1",
            json_body={"containers": 3},
        )
        self.assertEqual(resp.status_code, 200)
        resp._mocks["exists"].assert_awaited_once_with("agent", "agent-1")
        args, kwargs = resp._mocks["save"].await_args
        self.assertEqual(args[0], "agent-1")
        self.assertEqual(args[1], {"containers": 3})
        self.assertEqual(kwargs["target_type"], "agent")

    def test_put_rejects_unknown_and_negative_fields(self) -> None:
        unknown = self._call(
            "PUT",
            "/api/concurrency-limits/agent/agent-1",
            json_body={"containers": 1, "limit": 2},
        )
        self.assertEqual(unknown.status_code, 422)
        negative = self._call(
            "PUT",
            "/api/concurrency-limits/agent/agent-1",
            json_body={"containers": -1},
        )
        self.assertEqual(negative.status_code, 422)

    def test_put_persists_resolved_scene_when_not_provided(self) -> None:
        resp = self._call(
            "PUT",
            "/api/concurrency-limits/agent/agent-1",
            json_body={"containers": 2},
            target_scene="P2024146",
        )
        self.assertEqual(resp.status_code, 200)
        _, kwargs = resp._mocks["save"].await_args
        self.assertEqual(kwargs["scene_code"], "P2024146")

    def test_put_rejects_scene_mismatch_with_target(self) -> None:
        resp = self._call(
            "PUT",
            "/api/concurrency-limits/agent/agent-1",
            json_body={"containers": 2, "scene_code": "OTHER"},
            target_scene="P2024146",
        )
        self.assertEqual(resp.status_code, 422)
        resp._mocks["save"].assert_not_awaited()

    def test_target_existence_check_maps_failures_to_404(self) -> None:
        from fastapi import HTTPException

        from bocomadp.services.agent_service import AgentServiceError

        async def run():
            with patch(
                "bocomadp.services.agent_service.AgentService.get_agent",
                new=AsyncMock(side_effect=AgentServiceError("missing")),
            ):
                await usage._require_target_exists("agent", "missing")

        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(run())
        self.assertEqual(ctx.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
