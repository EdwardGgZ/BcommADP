"""目标 SDK /api/manage 的异步客户端。"""

from __future__ import annotations

import json
from typing import Any

import httpx

from ..config import SdkAdapterSettings
from ..ids import to_agent_code


class ManageClientError(RuntimeError):
    """manage API 调用失败。"""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(f"manage API failed with {status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


class ManageClient:
    """把平台 agent_id 映射为 SDK agent_code 后调用 manage API。"""

    def __init__(
        self,
        settings: SdkAdapterSettings | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or SdkAdapterSettings.from_env()
        self._client = client

    def _url(self, path: str) -> str:
        return f"{self.settings.base_url.rstrip('/')}{path}"

    def _headers(self) -> dict[str, str]:
        if not self.settings.admin_token:
            return {}
        return {self.settings.admin_token_header: self.settings.admin_token}

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        kwargs: dict[str, Any] = {
            "headers": self._headers(),
            "params": params,
        }
        if payload is not None:
            kwargs["json"] = payload

        if self._client is not None:
            response = await self._client.request(
                method, self._url(path), **kwargs
            )
        else:
            async with httpx.AsyncClient(
                timeout=self.settings.timeout_seconds
            ) as client:
                response = await client.request(
                    method, self._url(path), **kwargs
                )

        if response.is_error:
            raise ManageClientError(response.status_code, response.text)
        if not response.content:
            return None
        return response.json()

    async def list_resources(
        self,
        resource: str,
        *,
        limit: int = 100,
        offset: int = 0,
        keyword: str | None = None,
    ) -> Any:
        """通用资源列表。"""
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if keyword:
            params["keyword"] = keyword
        return await self._request(
            "GET", f"{self.settings.manage_prefix}/{resource}", params=params
        )

    async def create_resource(
        self, resource: str, payload: dict[str, Any]
    ) -> Any:
        """通用资源创建。"""
        return await self._request(
            "POST",
            f"{self.settings.manage_prefix}/{resource}",
            payload=payload,
        )

    async def get_resource(self, resource: str, *codes: str) -> Any:
        """通用资源读取。"""
        suffix = "/".join(codes)
        return await self._request(
            "GET", f"{self.settings.manage_prefix}/{resource}/{suffix}"
        )

    async def update_resource(
        self, resource: str, *codes: str, payload: dict[str, Any]
    ) -> Any:
        """通用资源更新。"""
        suffix = "/".join(codes)
        return await self._request(
            "PUT",
            f"{self.settings.manage_prefix}/{resource}/{suffix}",
            payload=payload,
        )

    async def delete_resource(self, resource: str, *codes: str) -> Any:
        """通用资源删除。"""
        suffix = "/".join(codes)
        return await self._request(
            "DELETE", f"{self.settings.manage_prefix}/{resource}/{suffix}"
        )

    async def bind_skill(
        self,
        agent_id: str,
        skill_code: str,
        skill_name: str | None = None,
    ) -> Any:
        """给 Agent 绑定技能。"""
        return await self.create_resource(
            "agent-skills",
            {
                "agent_code": to_agent_code(agent_id),
                "skill_code": skill_code,
                "skill_name": skill_name or skill_code,
            },
        )

    async def unbind_skill(self, agent_id: str, skill_code: str) -> Any:
        """解除 Agent 技能绑定。"""
        return await self.delete_resource(
            "agent-skills", to_agent_code(agent_id), skill_code
        )

    async def bind_tool(
        self,
        agent_id: str,
        tool_code: str,
        tool_name: str | None = None,
        tool_filter: dict[str, Any] | None = None,
    ) -> Any:
        """给 Agent 绑定 MCP 工具。"""
        payload: dict[str, Any] = {
            "agent_code": to_agent_code(agent_id),
            "tool_code": tool_code,
            "tool_name": tool_name or tool_code,
        }
        if tool_filter is not None:
            payload["tool_filter"] = tool_filter
        return await self.create_resource("agent-tools", payload)

    async def unbind_tool(self, agent_id: str, tool_code: str) -> Any:
        """解除 Agent MCP 工具绑定。"""
        return await self.delete_resource(
            "agent-tools", to_agent_code(agent_id), tool_code
        )

    async def list_agents(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        keyword: str | None = None,
    ) -> Any:
        """列出 Agent。"""
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if keyword:
            params["keyword"] = keyword
        return await self._request(
            "GET", f"{self.settings.manage_prefix}/agents", params=params
        )

    async def create_agent(
        self, agent_id: str, payload: dict[str, Any]
    ) -> Any:
        """按平台 agent_id 创建 SDK Agent。"""
        agent_code = to_agent_code(agent_id)
        body = dict(payload)
        body["agent_code"] = agent_code
        return await self._request(
            "POST",
            f"{self.settings.manage_prefix}/agents",
            payload=body,
        )

    async def get_agent(self, agent_id: str) -> Any:
        """读取 Agent 基础配置。"""
        agent_code = to_agent_code(agent_id)
        return await self._request(
            "GET", f"{self.settings.manage_prefix}/agents/{agent_code}"
        )

    async def update_agent(
        self, agent_id: str, payload: dict[str, Any]
    ) -> Any:
        """更新 Agent 基础配置。"""
        agent_code = to_agent_code(agent_id)
        return await self._request(
            "PUT",
            f"{self.settings.manage_prefix}/agents/{agent_code}",
            payload=payload,
        )

    async def get_profile(self, agent_id: str) -> Any:
        """读取 Agent profile 聚合配置。"""
        agent_code = to_agent_code(agent_id)
        return await self._request(
            "GET",
            f"{self.settings.manage_prefix}/agents/{agent_code}/profile",
        )

    async def update_profile(
        self, agent_id: str, payload: dict[str, Any]
    ) -> Any:
        """更新 Agent profile 聚合配置。"""
        agent_code = to_agent_code(agent_id)
        return await self._request(
            "PUT",
            f"{self.settings.manage_prefix}/agents/{agent_code}/profile",
            payload=payload,
        )

    async def delete_agent(self, agent_id: str) -> Any:
        """删除 Agent。"""
        agent_code = to_agent_code(agent_id)
        return await self._request(
            "DELETE", f"{self.settings.manage_prefix}/agents/{agent_code}"
        )

    async def export_agents(self, agent_ids: list[str]) -> Any:
        """导出包含 skills/tools 绑定的完整配置包。"""
        return await self._request(
            "POST",
            f"{self.settings.manage_prefix}/agents/export",
            payload={"agentCodes": [to_agent_code(i) for i in agent_ids]},
        )

    async def import_agents(self, package: dict[str, Any]) -> Any:
        """导入配置包并触发热更。"""
        return await self._request(
            "POST",
            f"{self.settings.manage_prefix}/agents/import",
            payload=package,
        )

    async def list_skills(self) -> Any:
        """列出技能资源。"""
        return await self._request(
            "GET", f"{self.settings.manage_prefix}/skills"
        )

    async def list_tools(self) -> Any:
        """列出 MCP 工具资源。"""
        return await self._request(
            "GET", f"{self.settings.manage_prefix}/tools"
        )

    async def list_local_tools(self) -> Any:
        """列出本地工具资源。"""
        return await self._request(
            "GET", f"{self.settings.manage_prefix}/local-tools"
        )
