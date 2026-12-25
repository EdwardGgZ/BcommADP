"""上传新建 MCP 服务接口测试（标准 mcpServers → SDK tool_config）。"""

from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, HTTPException
from identity_support import install_test_identity

from bocomadp.config import SdkAdapterSettings
from bocomadp.products import tools
from bocomadp.sdk.manage_client import ManageClient, ManageClientError


class _ManageToolsClient(ManageClient):
    def __init__(self, existing: set[str] | None = None) -> None:
        super().__init__(SdkAdapterSettings(base_url="http://sdk.test"))
        self.existing = set(existing or ())
        self.created: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.updated: list[tuple[str, dict[str, Any]]] = []

    async def get_resource(self, resource: str, *codes: str) -> Any:
        if codes and codes[0] in self.existing:
            return {"toolCode": codes[0]}
        raise ManageClientError(404, "not found")

    async def create_resource(
        self, resource: str, payload: dict[str, Any], **_: Any
    ) -> Any:
        assert resource == "tools"
        self.created.append(payload)
        self.existing.add(payload["tool_code"])
        return {
            "resource": "tools",
            "item": {
                "toolCode": payload["tool_code"],
                "toolName": payload["tool_name"],
                "toolType": payload["tool_type"],
                "description": payload["description"],
                "status": payload["status"],
                "toolConfig": payload["tool_config"],
            },
        }

    async def update_resource(
        self, resource: str, *codes: str, payload: dict[str, Any]
    ) -> Any:
        self.updated.append((codes[0], payload))
        return {"toolCode": codes[0], **payload}

    async def delete_resource(self, resource: str, *codes: str) -> Any:
        self.deleted.append(codes[0])
        return None


class McpCreateApiTests(unittest.TestCase):
    def _call(
        self,
        method: str,
        path: str,
        *,
        reviewer: bool = True,
        json_body: dict[str, Any] | None = None,
        client: _ManageToolsClient | None = None,
    ) -> tuple[httpx.Response, _ManageToolsClient]:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(tools.router)
        manage = client or _ManageToolsClient()

        guard = (
            AsyncMock(return_value="admin")
            if reviewer
            else AsyncMock(side_effect=HTTPException(status_code=403, detail="forbidden"))
        )

        async def run() -> httpx.Response:
            with patch.object(tools, "_client", return_value=manage), patch.object(
                tools, "get_backend", return_value="sdk"
            ), patch.object(tools, "require_reviewer", new=guard):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                ) as http:
                    return await http.request(
                        method,
                        path,
                        headers={"X-User-ID": "admin"},
                        json=json_body,
                    )

        return asyncio.run(run()), manage

    def test_create_http_mcp_writes_sdk_tool_config(self) -> None:
        body = {
            "mcpServers": {
                "custom-http": {
                    "type": "streamableHttp",
                    "name": "自定义 HTTP",
                    "description": "业务接口",
                    "baseUrl": "http://mcp.local/mcp",
                    "headers": {"Jumpcloud-Env": "BASE"},
                    "timeout": 45,
                }
            }
        }
        response, manage = self._call("POST", "/api/mcps", json_body=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["id"], "custom-http")
        self.assertEqual(response.json()["displayName"], "自定义 HTTP")
        self.assertEqual(response.json()["serverUrl"], "http://mcp.local/mcp")
        self.assertEqual(len(manage.created), 1)
        row = manage.created[0]
        self.assertEqual(row["tool_code"], "custom-http")
        self.assertEqual(row["tool_type"], "mcp_http")
        self.assertEqual(row["status"], 1)
        self.assertEqual(row["tool_config"]["type"], "streamableHttp")
        self.assertEqual(row["tool_config"]["headers"], {"Jumpcloud-Env": "BASE"})
        self.assertEqual(row["tool_config"]["timeout"], 45)

    def test_create_stdio_mcp_infers_tool_type(self) -> None:
        body = {
            "mcpServers": {
                "custom-stdio": {
                    "command": "npx",
                    "args": ["@playwright/mcp@latest"],
                    "isActive": False,
                }
            }
        }
        response, manage = self._call("POST", "/api/mcps", json_body=body)
        self.assertEqual(response.status_code, 200, response.text)
        row = manage.created[0]
        self.assertEqual(row["tool_type"], "mcp_stdio")
        self.assertEqual(row["status"], 0)
        self.assertEqual(row["tool_config"]["command"], "npx")

    def test_duplicate_code_returns_409(self) -> None:
        body = {"mcpServers": {"exists": {"baseUrl": "http://mcp.local/mcp"}}}
        response, manage = self._call(
            "POST", "/api/mcps", json_body=body, client=_ManageToolsClient({"exists"})
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(manage.created, [])

    def test_invalid_config_is_rejected(self) -> None:
        cases = [
            {"mcpServers": {"bad name!": {"baseUrl": "http://mcp.local/mcp"}}},
            {"mcpServers": {"no-url": {"type": "streamableHttp"}}},
            {"mcpServers": {"bad-headers": {"baseUrl": "http://a", "headers": {"x": 1}}}},
            {"mcpServers": {"bad-timeout": {"baseUrl": "http://a", "timeout": -1}}},
            {
                "mcpServers": {
                    "a": {"baseUrl": "http://a"},
                    "b": {"baseUrl": "http://b"},
                }
            },
        ]
        for body in cases:
            with self.subTest(body=body):
                response, manage = self._call("POST", "/api/mcps", json_body=body)
                self.assertIn(response.status_code, (400, 422))
                self.assertEqual(manage.created, [])

    def test_delete_requires_reviewer(self) -> None:
        response, manage = self._call("DELETE", "/api/mcp/custom-http", reviewer=False)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(manage.deleted, [])

    def test_delete_sdk_mcp_calls_manage(self) -> None:
        response, manage = self._call("DELETE", "/api/mcp/custom-http")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(manage.deleted, ["custom-http"])
