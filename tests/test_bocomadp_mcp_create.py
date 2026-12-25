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
from bocomadp.products.tools import _mcp_server_row
from bocomadp.sdk.manage_client import ManageClient, ManageClientError


class _ManageToolsClient(ManageClient):
    def __init__(self, existing: set[str] | None = None) -> None:
        super().__init__(SdkAdapterSettings(base_url="http://sdk.test"))
        self.items: dict[str, dict[str, Any]] = {}
        for code in existing or ():
            self.items[code] = self._sdk_row(code, _mcp_server_row(code, {"baseUrl": "http://mcp.local/mcp"}))
        self.created: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.updated: list[tuple[str, dict[str, Any]]] = []

    @staticmethod
    def _sdk_row(code: str, row: dict[str, Any]) -> dict[str, Any]:
        """模拟 SDK manage ``tools`` 资源的驼峰返回形态。"""
        return {
            "toolCode": code,
            "toolName": row["tool_name"],
            "toolType": row["tool_type"],
            "description": row["description"],
            "status": row["status"],
            "toolConfig": row["tool_config"],
        }

    async def get_resource(self, resource: str, *codes: str) -> Any:
        if codes and codes[0] in self.items:
            return self.items[codes[0]]
        raise ManageClientError(404, "not found")

    async def create_resource(
        self, resource: str, payload: dict[str, Any], **_: Any
    ) -> Any:
        assert resource == "tools"
        self.created.append(payload)
        item = self._sdk_row(payload["tool_code"], payload)
        self.items[payload["tool_code"]] = item
        return {"resource": resource, "item": item}

    async def update_resource(
        self, resource: str, *codes: str, payload: dict[str, Any]
    ) -> Any:
        assert resource == "tools"
        self.updated.append((codes[0], payload))
        item = self._sdk_row(codes[0], payload)
        self.items[codes[0]] = item
        return {"resource": resource, "item": item}

    async def delete_resource(self, resource: str, *codes: str) -> Any:
        self.deleted.append(codes[0])
        self.items.pop(codes[0], None)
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

    def test_schema_endpoint_exposes_form_contract(self) -> None:
        response, _ = self._call("GET", "/api/mcp-schema")
        self.assertEqual(response.status_code, 200, response.text)
        schema = response.json()
        self.assertRegex("my-service", schema["code"]["pattern"])
        self.assertNotRegex("bad name!", schema["code"]["pattern"])
        http = schema["transports"]["http"]
        self.assertIn("streamableHttp", http["types"])
        self.assertTrue(http["fields"]["baseUrl"]["required"])
        self.assertIn("https://", http["fields"]["baseUrl"]["prefixes"])
        self.assertTrue(schema["transports"]["stdio"]["fields"]["command"]["required"])

    def test_get_mcp_returns_mcp_servers_for_form(self) -> None:
        body = {
            "mcpServers": {
                "custom-http": {
                    "type": "streamableHttp",
                    "name": "自定义 HTTP",
                    "description": "业务接口",
                    "isActive": True,
                    "baseUrl": "http://mcp.local/mcp",
                    "headers": {"Jumpcloud-Env": "BASE"},
                    "timeout": 45,
                }
            }
        }
        response, manage = self._call("POST", "/api/mcps", json_body=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["mcpServers"], body["mcpServers"])

        response, _ = self._call("GET", "/api/mcp/custom-http", client=manage)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["mcpServers"], body["mcpServers"])

    def test_update_mcp_reuses_create_contract(self) -> None:
        created_body = {
            "mcpServers": {
                "custom-http": {
                    "name": "自定义 HTTP",
                    "description": "业务接口",
                    "isActive": True,
                    "baseUrl": "http://mcp.local/mcp",
                }
            }
        }
        _, manage = self._call("POST", "/api/mcps", json_body=created_body)
        updated_body = {
            "mcpServers": {
                "custom-http": {
                    "type": "sse",
                    "name": "自定义 HTTP 新版",
                    "description": "更新后的描述",
                    "isActive": False,
                    "baseUrl": "http://mcp.local/sse",
                    "headers": {"Jumpcloud-Env": "BASE"},
                    "timeout": 30,
                }
            }
        }
        response, manage = self._call(
            "PATCH", "/api/mcp/custom-http", json_body=updated_body, client=manage
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["mcpServers"], updated_body["mcpServers"])
        self.assertEqual(response.json()["toolType"], "mcp_http")
        self.assertFalse(response.json()["enabled"])
        self.assertEqual(len(manage.updated), 1)
        self.assertEqual(manage.updated[0][1]["tool_config"]["type"], "sse")

    def test_update_rejects_code_change_and_invalid_config(self) -> None:
        cases = [
            {"mcpServers": {"another": {"baseUrl": "http://mcp.local/mcp"}}},
            {"mcpServers": {"custom-http": {"type": "streamableHttp"}}},
            {"mcpServers": {"custom-http": {"baseUrl": "http://a"}, "extra": {}}},
        ]
        for body in cases:
            with self.subTest(body=body):
                response, manage = self._call(
                    "PATCH", "/api/mcp/custom-http", json_body=body
                )
                self.assertIn(response.status_code, (400, 422))
                self.assertEqual(manage.updated, [])

    def test_update_requires_reviewer(self) -> None:
        body = {"mcpServers": {"custom-http": {"baseUrl": "http://mcp.local/mcp"}}}
        response, manage = self._call(
            "PATCH", "/api/mcp/custom-http", reviewer=False, json_body=body
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(manage.updated, [])
