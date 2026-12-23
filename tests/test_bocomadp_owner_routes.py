"""智能体 owner 隔离路由测试。"""

from __future__ import annotations

import asyncio
import unittest
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from identity_support import install_test_identity

from bocomadp.products import ownership
from bocomadp.routers import agent as agent_routes
from bocomadp.sdk.manage_client import ManageClientError


class _FakeService:
    def __init__(self) -> None:
        self.agents: dict[str, dict[str, Any]] = {
            "alice-agent": {
                "agent_code": "alice-agent",
                "name": "Alice 助手",
                "created_by": "alice",
            },
            "bob-agent": {
                "agent_code": "bob-agent",
                "name": "Bob 助手",
                "created_by": "bob",
            },
        }
        self.updated: list[dict[str, Any]] = []

    async def list_agents(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        keyword: str | None = None,
        owner: str | None = None,
    ) -> dict[str, Any]:
        items = list(self.agents.values())
        if owner is not None:
            items = [item for item in items if item.get("created_by") == owner]
        return {"items": items[offset:offset + limit], "total": len(items)}

    async def get_agent(self, agent_code: str) -> dict[str, Any]:
        if agent_code not in self.agents:
            raise ManageClientError(404, "agent_not_found")
        return dict(self.agents[agent_code])

    async def update_agent(
        self, agent_code: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self.updated.append({"code": agent_code, "payload": payload})
        self.agents[agent_code].update(payload)
        return dict(self.agents[agent_code])


class OwnerIsolationTests(unittest.TestCase):
    def _call(
        self,
        method: str,
        path: str,
        *,
        user: str,
        reviewer: bool = False,
        json: dict[str, Any] | None = None,
    ) -> httpx.Response:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(agent_routes.router)
        service = _FakeService()

        class _FakeOrch:
            async def member_index(self) -> dict:
                return {}

        async def run() -> httpx.Response:
            with patch.object(
                agent_routes, "_service", return_value=service
            ), patch.object(
                agent_routes, "is_reviewer", new=AsyncMock(return_value=reviewer)
            ), patch.object(
                ownership, "is_reviewer", new=AsyncMock(return_value=reviewer)
            ), patch.object(
                agent_routes,
                "attach_publish_state",
                new=AsyncMock(return_value=None),
            ), patch.object(
                agent_routes, "_orchestration_service", return_value=_FakeOrch()
            ), patch.object(
                agent_routes, "_record_after_change", new=AsyncMock()
            ):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://test",
                ) as client:
                    return await client.request(
                        method,
                        path,
                        headers={"X-User-ID": user},
                        json=json,
                    )

        return asyncio.run(run())

    def test_list_only_returns_own_agents_for_normal_user(self) -> None:
        response = self._call("GET", "/platform/agents", user="alice")
        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        self.assertEqual([item["agent_code"] for item in items], ["alice-agent"])

    def test_reviewer_can_see_all_agents(self) -> None:
        response = self._call(
            "GET", "/platform/agents", user="admin", reviewer=True
        )
        self.assertEqual(response.status_code, 200)
        codes = sorted(item["agent_code"] for item in response.json()["items"])
        self.assertEqual(codes, ["alice-agent", "bob-agent"])

    def test_get_and_update_reject_non_owner(self) -> None:
        detail = self._call("GET", "/platform/agents/bob-agent", user="alice")
        self.assertEqual(detail.status_code, 403)
        updated = self._call(
            "PUT",
            "/platform/agents/bob-agent",
            user="alice",
            json={"name": "改坏"},
        )
        self.assertEqual(updated.status_code, 403)
        allowed = self._call(
            "PUT",
            "/platform/agents/bob-agent",
            user="alice",
            reviewer=True,
            json={"name": "管理员修改"},
        )
        self.assertEqual(allowed.status_code, 200)


if __name__ == "__main__":
    unittest.main()
