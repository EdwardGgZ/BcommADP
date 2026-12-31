"""技能/工具绑定服务单元测试。

绑定写走 ``agents/{code}/profile`` 全量覆盖，以触发 SDK 运行态热更新；
测试按「GET profile → PUT profile」的实际调用序列断言。
"""

from __future__ import annotations

import asyncio
import copy
import json
import unittest
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from identity_support import install_test_identity

from bocomadp import (
    ManageClient,
    SdkAdapterSettings,
    SkillService,
    ToolService,
)
from bocomadp.products import tool_access

SETTINGS = SdkAdapterSettings(base_url="http://sdk.test")
PROFILE_GET_URL = "http://sdk.test/api/manage/agents/profile/get"
PROFILE_UPDATE_URL = "http://sdk.test/api/manage/agents/profile/update"
LOCAL_TOOLS_URL = "http://sdk.test/api/manage/local-tools"

Call = tuple[str, str, dict[str, Any] | None]


def _profile_handler(
    profile: dict[str, Any], calls: list[Call]
) -> Any:
    """profile/get 返回当前 profile，profile/update 覆盖并记录。"""

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content) if request.content else None
        url = str(request.url)
        calls.append((request.method, url, payload))
        if url == PROFILE_GET_URL:
            return httpx.Response(200, json=profile)
        body = dict(payload or {})
        body.pop("code1", None)
        profile.update(body)
        return httpx.Response(200, json={"ok": True})

    return handler


class TestBindingServices(unittest.TestCase):
    def test_skill_bind_then_unbind_rewrites_profile(self) -> None:
        calls: list[Call] = []
        profile: dict[str, Any] = {"skills": [], "tools": []}

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    _profile_handler(profile, calls)
                )
            ) as http_client:
                service = SkillService(ManageClient(SETTINGS, http_client))
                await service.bind("agent-1", "skill-a", "技能A")
                await service.unbind("agent-1", "skill-a")

        asyncio.run(run())

        self.assertEqual(
            calls,
            [
                ("POST", PROFILE_GET_URL, {"code1": "agent-1"}),
                (
                    "POST",
                    PROFILE_UPDATE_URL,
                    {"code1": "agent-1", "skills": ["skill-a"]},
                ),
                ("POST", PROFILE_GET_URL, {"code1": "agent-1"}),
                (
                    "POST",
                    PROFILE_UPDATE_URL,
                    {"code1": "agent-1", "skills": []},
                ),
            ],
        )

    def test_tool_bind_writes_profile_with_filter(self) -> None:
        calls: list[Call] = []
        profile: dict[str, Any] = {"skills": [], "tools": []}

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    _profile_handler(profile, calls)
                )
            ) as http_client:
                service = ToolService(ManageClient(SETTINGS, http_client))
                await service.bind(
                    "agent-1",
                    "mcp-a",
                    "工具A",
                    {"tools": ["search"]},
                )

        asyncio.run(run())

        self.assertEqual(
            calls,
            [
                ("GET", LOCAL_TOOLS_URL, None),
                ("POST", PROFILE_GET_URL, {"code1": "agent-1"}),
                (
                    "POST",
                    PROFILE_UPDATE_URL,
                    {
                        "code1": "agent-1",
                        "tools": [
                            {
                                "tool_code": "mcp-a",
                                "tool_filter": {"tools": ["search"]},
                            }
                        ],
                    },
                ),
            ],
        )


class _ToolAccessManageClient:
    async def list_local_tools(self) -> dict[str, Any]:
        return {
            "items": [
                {"toolCode": "contact_search", "displayName": "通讯录查询"},
                {"toolCode": "list_l2_graphs", "displayName": "说明文字"},
            ]
        }

    async def list_resources(self, resource: str, **kwargs: Any) -> dict[str, Any]:
        if resource == "tools":
            return {
                "items": [
                    {
                        "toolCode": "mcp-demo",
                        "toolType": "mcp_http",
                        "toolName": "演示 MCP",
                    }
                ]
            }
        return {"items": []}


class _ToolAccessAgentService:
    def __init__(self, client: Any) -> None:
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
        self.profiles: dict[str, dict[str, Any]] = {
            "alice-agent": {"agent": {"local_tools": []}, "tools": []},
            "bob-agent": {"agent": {"local_tools": []}, "tools": []},
        }
        self.agent_updates: list[tuple[str, dict[str, Any]]] = []
        self.profile_updates: list[tuple[str, dict[str, Any]]] = []

    async def list_agents(self, **kwargs: Any) -> dict[str, Any]:
        return {"items": list(self.agents.values()), "total": len(self.agents)}

    async def get_profile(self, agent_code: str) -> dict[str, Any]:
        return copy.deepcopy(self.profiles[agent_code])

    async def update_agent(
        self, agent_code: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self.agent_updates.append((agent_code, dict(payload)))
        self.profiles[agent_code]["agent"].update(payload)
        return dict(self.agents[agent_code])

    async def update_profile(
        self, agent_code: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self.profile_updates.append((agent_code, dict(payload)))
        self.profiles[agent_code].update(payload)
        return {"ok": True}


class ToolAccessRouteTests(unittest.TestCase):
    def _call(
        self,
        method: str,
        path: str,
        *,
        user: str,
        reviewer: bool = False,
        json: dict[str, Any] | None = None,
    ) -> tuple[httpx.Response, _ToolAccessManageClient, _ToolAccessAgentService]:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(tool_access.router)
        client = _ToolAccessManageClient()
        service = _ToolAccessAgentService(client)

        async def run() -> httpx.Response:
            with patch.object(
                tool_access, "_client", return_value=client
            ), patch.object(
                tool_access, "AgentService", return_value=service
            ), patch.object(
                tool_access, "is_reviewer", new=AsyncMock(return_value=reviewer)
            ):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://test",
                ) as http:
                    return await http.request(
                        method,
                        path,
                        headers={"X-User-ID": user},
                        json=json,
                    )

        return asyncio.run(run()), client, service

    def test_list_returns_chinese_display_names_and_bindings(self) -> None:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(tool_access.router)
        client = _ToolAccessManageClient()
        service = _ToolAccessAgentService(client)
        service.profiles["alice-agent"]["agent"]["local_tools"] = ["contact_search"]

        async def run() -> httpx.Response:
            with patch.object(
                tool_access, "_client", return_value=client
            ), patch.object(
                tool_access, "AgentService", return_value=service
            ):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://test",
                ) as http:
                    return await http.get(
                        "/api/tool-access",
                        headers={"X-User-ID": "alice"},
                    )

        response = asyncio.run(run())
        self.assertEqual(response.status_code, 200)
        items = {item["tool_code"]: item for item in response.json()["items"]}
        self.assertEqual(items["contact_search"]["display_name"], "通讯录查询")
        self.assertEqual(items["contact_search"]["agents"], ["alice-agent"])
        self.assertEqual(items["list_l2_graphs"]["display_name"], "查看编排图列表")
        self.assertEqual(items["mcp-demo"]["display_name"], "演示 MCP")

    def test_owner_can_update_local_tool_and_reviewer_can_update_mcp(self) -> None:
        response, _, service = self._call(
            "PUT",
            "/api/tool-access/local/contact_search",
            user="alice",
            json={"agents": ["alice-agent"]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            service.agent_updates,
            [("alice-agent", {"local_tools": ["contact_search"]})],
        )
        denied, _, _ = self._call(
            "PUT",
            "/api/tool-access/local/contact_search",
            user="bob",
            json={"agents": ["alice-agent"]},
        )
        self.assertEqual(denied.status_code, 403)
        allowed, _, reviewer_service = self._call(
            "PUT",
            "/api/tool-access/mcp/mcp-demo",
            user="admin",
            reviewer=True,
            json={"agents": ["alice-agent", "bob-agent"]},
        )
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.json()["added"], ["alice-agent", "bob-agent"])
        self.assertEqual(len(reviewer_service.profile_updates), 2)
        self.assertEqual(
            reviewer_service.profile_updates[0][1],
            {"tools": ["mcp-demo"]},
        )


if __name__ == "__main__":
    unittest.main()
