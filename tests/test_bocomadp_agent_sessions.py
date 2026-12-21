"""智能体市场历史会话端点契约测试。

覆盖 /api/agent-sessions 的按智能体过滤、身份透传、分页与上游失败处理。
"""

from __future__ import annotations

import asyncio
import unittest
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from identity_support import install_test_identity

from bocomadp.products import usage as product_usage
from bocomadp.sdk.manage_client import ManageClientError


SESSIONS = [
    {"id": "s1", "title": "A-1", "agentCode": "agent_a", "updatedAt": "2026-01-03T10:00:00"},
    {"id": "s2", "title": "B-1", "agentCode": "agent_b", "updatedAt": "2026-01-04T10:00:00"},
    {"id": "s3", "title": "A-2", "agentCode": "agent_a", "updatedAt": "2026-01-01T10:00:00"},
]


class AgentSessionsEndpointTest(unittest.TestCase):
    def _app(self) -> FastAPI:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(product_usage.router)
        return app

    async def _request(self, query: str, headers: dict[str, str] | None = None):
        transport = httpx.ASGITransport(app=self._app())
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            return await client.get(
                f"/api/agent-sessions{query}",
                headers={"X-User-ID": "alice", **(headers or {})},
            )

    def test_filter_by_agent_sorted_and_paginated(self) -> None:
        async def run() -> None:
            with patch.object(
                product_usage.ManageClient,
                "list_sdk_sessions_for_user",
                new=AsyncMock(return_value=SESSIONS),
            ):
                resp = await self._request("?agent_code=agent_a&limit=1&offset=0")
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertEqual(body["total"], 2)
            self.assertEqual([s["id"] for s in body["sessions"]], ["s1"])

        asyncio.run(run())

    def test_no_agent_returns_all_sessions(self) -> None:
        async def run() -> None:
            with patch.object(
                product_usage.ManageClient,
                "list_sdk_sessions_for_user",
                new=AsyncMock(return_value=SESSIONS),
            ):
                resp = await self._request("?limit=10&offset=0")
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertEqual(body["total"], 3)
            self.assertEqual(
                [s["id"] for s in body["sessions"]], ["s2", "s1", "s3"]
            )

        asyncio.run(run())

    def test_identity_headers_forwarded_to_sdk(self) -> None:
        async def run() -> None:
            mock = AsyncMock(return_value=SESSIONS)
            with patch.object(
                product_usage.ManageClient,
                "list_sdk_sessions_for_user",
                new=mock,
            ):
                await self._request(
                    "?agent_code=agent_a",
                    headers={"guwptoken": "token-xyz", "X-User-ID": "alice"},
                )
            args, _ = mock.call_args
            self.assertIn("guwptoken", args[0])
            self.assertEqual(args[0]["guwptoken"], "token-xyz")

        asyncio.run(run())

    def test_upstream_failure_maps_502(self) -> None:
        async def run() -> None:
            with patch.object(
                product_usage.ManageClient,
                "list_sdk_sessions_for_user",
                new=AsyncMock(side_effect=ManageClientError(500, "boom")),
            ):
                resp = await self._request("?agent_code=agent_a")
            self.assertEqual(resp.status_code, 502)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
