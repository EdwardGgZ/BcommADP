"""目标 SDK /api/manage 的异步客户端。"""

from __future__ import annotations

import json
from typing import Any

import httpx

from ..config import SdkAdapterSettings
from ..ids import to_agent_code

# SDK 网关识别用户所用的身份头（与前端 request.js 注入头一致）。
# 转发时只放行这些，避免把 Host/Content-Length 等客户端专属头带给 SDK。
_IDENTITY_HEADERS = frozenset(
    {
        "guwp-token",
        "guwptoken",
        "loginname",
        "usercode",
        "x-user-code",
        "x-user-id",
    }
)


class ManageClientError(RuntimeError):
    """manage API 调用失败。"""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(f"manage API failed with {status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


class ManageClient:
    """把平台 agent_code 映射为 SDK agent_code 后调用 manage API。"""

    def __init__(
        self,
        settings: SdkAdapterSettings | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or SdkAdapterSettings.from_env()
        self._client = client

    def _url(self, path: str) -> str:
        return f"{self.settings.base_url.rstrip('/')}{path}"

    def _headers(self, operator: str | None = None) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.settings.admin_token:
            headers[self.settings.admin_token_header] = self.settings.admin_token
        # SDK 以 X-User-ID 作为审计列 created_by 的操作人来源
        if operator:
            headers["X-User-ID"] = operator
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        operator: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        headers = self._headers(operator)
        if extra_headers:
            headers.update(extra_headers)
        kwargs: dict[str, Any] = {
            "headers": headers,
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
        self,
        resource: str,
        payload: dict[str, Any],
        *,
        operator: str | None = None,
    ) -> Any:
        """通用资源创建。"""
        return await self._request(
            "POST",
            f"{self.settings.manage_prefix}/{resource}",
            payload=payload,
            operator=operator,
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
        agent_code: str,
        skill_code: str,
        skill_name: str | None = None,
    ) -> Any:
        """给 Agent 绑定技能。"""
        return await self.create_resource(
            "agent-skills",
            {
                "agent_code": to_agent_code(agent_code),
                "skill_code": skill_code,
                "skill_name": skill_name or skill_code,
            },
        )

    async def unbind_skill(self, agent_code: str, skill_code: str) -> Any:
        """解除 Agent 技能绑定。"""
        return await self.delete_resource(
            "agent-skills", to_agent_code(agent_code), skill_code
        )

    async def bind_tool(
        self,
        agent_code: str,
        tool_code: str,
        tool_name: str | None = None,
        tool_filter: dict[str, Any] | None = None,
    ) -> Any:
        """给 Agent 绑定 MCP 工具。"""
        payload: dict[str, Any] = {
            "agent_code": to_agent_code(agent_code),
            "tool_code": tool_code,
            "tool_name": tool_name or tool_code,
        }
        if tool_filter is not None:
            payload["tool_filter"] = tool_filter
        return await self.create_resource("agent-tools", payload)

    async def unbind_tool(self, agent_code: str, tool_code: str) -> Any:
        """解除 Agent MCP 工具绑定。"""
        return await self.delete_resource(
            "agent-tools", to_agent_code(agent_code), tool_code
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
        self,
        agent_code: str,
        payload: dict[str, Any],
        *,
        operator: str | None = None,
    ) -> Any:
        """按平台 agent_code 创建 SDK Agent；operator 写入 created_by。"""
        agent_code = to_agent_code(agent_code)
        body = dict(payload)
        body["agent_code"] = agent_code
        return await self._request(
            "POST",
            f"{self.settings.manage_prefix}/agents",
            payload=body,
            operator=operator,
        )

    async def get_agent(self, agent_code: str) -> Any:
        """读取 Agent 基础配置。"""
        agent_code = to_agent_code(agent_code)
        return await self._request(
            "GET", f"{self.settings.manage_prefix}/agents/{agent_code}"
        )

    async def update_agent(
        self, agent_code: str, payload: dict[str, Any]
    ) -> Any:
        """更新 Agent 基础配置。"""
        agent_code = to_agent_code(agent_code)
        return await self._request(
            "PUT",
            f"{self.settings.manage_prefix}/agents/{agent_code}",
            payload=payload,
        )

    async def get_profile(self, agent_code: str) -> Any:
        """读取 Agent profile 聚合配置。"""
        agent_code = to_agent_code(agent_code)
        return await self._request(
            "GET",
            f"{self.settings.manage_prefix}/agents/{agent_code}/profile",
        )

    async def update_profile(
        self, agent_code: str, payload: dict[str, Any]
    ) -> Any:
        """更新 Agent profile 聚合配置。"""
        agent_code = to_agent_code(agent_code)
        return await self._request(
            "PUT",
            f"{self.settings.manage_prefix}/agents/{agent_code}/profile",
            payload=payload,
        )

    async def delete_agent(self, agent_code: str) -> Any:
        """删除 Agent。"""
        agent_code = to_agent_code(agent_code)
        return await self._request(
            "DELETE", f"{self.settings.manage_prefix}/agents/{agent_code}"
        )

    async def export_agents(
        self, agent_codes: list[str], *, operator: str | None = None
    ) -> Any:
        """导出包含 skills/tools 绑定的完整配置包。"""
        return await self._request(
            "POST",
            f"{self.settings.manage_prefix}/agents/export",
            payload={"agentCodes": [to_agent_code(code) for code in agent_codes]},
            operator=operator,
        )

    async def import_agents(
        self, package: dict[str, Any], *, operator: str | None = None
    ) -> Any:
        """导入配置包并触发热更。"""
        return await self._request(
            "POST",
            f"{self.settings.manage_prefix}/agents/import",
            payload=package,
            operator=operator,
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

    # ── SDK 原生能力代理（非 manage 前缀）────────────────────

    async def sdk_request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        """调用 SDK 公开 API；path 以 / 开头，自动附加 api_prefix。"""
        return await self._request(
            method,
            f"{self.settings.api_prefix}{path}",
            params=params,
            payload=payload,
            extra_headers=extra_headers,
        )

    async def list_config_skills(self, status_filter: str | None = None) -> Any:
        """SDK 运行时技能配置列表。"""
        params = {"statusFilter": status_filter} if status_filter else None
        return await self.sdk_request("GET", "/config/skills", params=params)

    async def get_config_skill(self, skill_name: str) -> Any:
        return await self.sdk_request("GET", f"/config/skills/{skill_name}")

    async def list_config_mcp_tools(self, enabled_only: bool = False) -> Any:
        """SDK 运行时 MCP 工具配置列表。"""
        params = {"enabledOnly": True} if enabled_only else None
        return await self.sdk_request("GET", "/config/mcp-tools", params=params)

    async def get_config_mcp_tool(self, tool_name: str) -> Any:
        return await self.sdk_request("GET", f"/config/mcp-tools/{tool_name}")

    @staticmethod
    def _skill_hub_headers(
        login_name: str = "", channel: str = ""
    ) -> dict[str, str]:
        """SkillHub 请求使用当前用户 OA 登录；未传时由 SDK 回落环境默认账号。"""
        headers: dict[str, str] = {}
        if login_name:
            headers["X-Skill-Login-Name"] = login_name
        if channel:
            headers["X-Skill-Channel"] = channel
        return headers

    async def list_skill_hub(
        self, payload: dict[str, Any], *, login_name: str = "", channel: str = ""
    ) -> Any:
        """交心 SkillHub 分页列表。"""
        return await self.sdk_request(
            "POST",
            "/skill/jiaoxin/list",
            payload=payload,
            extra_headers=self._skill_hub_headers(login_name, channel),
        )

    async def get_skill_hub_content(
        self, payload: dict[str, Any], *, login_name: str = "", channel: str = ""
    ) -> Any:
        return await self.sdk_request(
            "POST",
            "/skill/jiaoxin/content",
            payload=payload,
            extra_headers=self._skill_hub_headers(login_name, channel),
        )

    async def download_skill_hub(
        self, payload: dict[str, Any], *, login_name: str = "", channel: str = ""
    ) -> Any:
        return await self.sdk_request(
            "POST",
            "/skill/jiaoxin/download",
            payload=payload,
            extra_headers=self._skill_hub_headers(login_name, channel),
        )

    async def install_skill_from_hub(self, payload: dict[str, Any]) -> Any:
        """把技能市场卡片安装为 SDK skill_config（database 模式生效）。"""
        return await self._request(
            "POST", f"{self.settings.manage_prefix}/skills/from-hub", payload=payload
        )

    async def upload_multimodal(
        self,
        *,
        filename: str,
        content: bytes,
        content_type: str,
        session_id: str = "",
        headers: dict[str, str] | None = None,
    ) -> Any:
        """调用 SDK 原生多模态上传接口（OSS 路径）。"""
        params = {"sessionId": session_id} if session_id else None
        merged = self._headers()
        if headers:
            merged.update(headers)
        url = self._url(f"{self.settings.api_prefix}/multimodal/upload")
        async with httpx.AsyncClient(timeout=self.settings.timeout_seconds) as client:
            response = await client.post(
                url,
                params=params,
                files={"file": (filename, content, content_type)},
                headers=merged,
            )
        if response.is_error:
            raise ManageClientError(response.status_code, response.text)
        return response.json()

    async def list_sdk_sessions(
        self, *, limit: int = 1000, offset: int = 0
    ) -> Any:
        """列出 SDK 原生会话，用于平台运营报表。"""
        return await self.sdk_request(
            "GET", "/sessions", params={"limit": limit, "offset": offset}
        )

    async def list_sdk_sessions_for_user(
        self, identity_headers: dict[str, str], *, limit: int = 1000
    ) -> Any:
        """以调用方身份列出 SDK 会话（SDK 按 ``guwp-token`` 识别归属）。

        ``list_sdk_sessions`` 带的是平台管理员凭证，拿到的是匿名视图；用户级
        会话列表必须把前端的原始身份头透传给 SDK 网关，由它解析 userCode 后
        按归属过滤。仅透传身份相关头，不转发 body/host 等端口专属字段。
        """
        passthrough = {
            key: value
            for key, value in identity_headers.items()
            if key.lower() in _IDENTITY_HEADERS
        }
        async with httpx.AsyncClient(
            timeout=self.settings.timeout_seconds
        ) as client:
            response = await client.get(
                self._url(f"{self.settings.api_prefix}/sessions"),
                params={"limit": limit},
                headers={**self._headers(), **passthrough},
            )
        if response.is_error:
            raise ManageClientError(response.status_code, response.text)
        return response.json() if response.content else None

    async def list_session_messages(
        self,
        session_id: str,
        *,
        limit: int = 1000,
        identity_headers: dict[str, str] | None = None,
    ) -> Any:
        """读取 SDK 原生会话消息，用于平台运营报表与排障。

        ``identity_headers`` 可选：排障场景按当前登录用户身份透传，由 SDK
        执行会话归属校验；不传时沿用平台服务身份（报表统计）。
        """
        extra: dict[str, str] | None = None
        if identity_headers:
            forwarded = {
                key: value
                for key, value in identity_headers.items()
                if key.lower() in _IDENTITY_HEADERS and value
            }
            extra = forwarded or None
        return await self.sdk_request(
            "GET",
            f"/sessions/{session_id}/messages",
            params={"limit": limit},
            extra_headers=extra,
        )

    async def list_session_outputs(self, session_id: str) -> Any:
        """SDK workspace 产物列表。"""
        return await self.sdk_request("GET", f"/sessions/{session_id}/outputs")

    async def download_session_output(self, session_id: str, name: str) -> Any:
        return await self.sdk_request(
            "GET", f"/sessions/{session_id}/outputs/{name}/download"
        )

    # ── 走 profile 的绑定写（触发 SDK 热更新）──────────────────

    @staticmethod
    def _skill_codes(skills: list[Any]) -> list[str]:
        """GET profile 返回 skillCode 对象，PUT 需字符串 code 列表。"""
        codes: list[str] = []
        for item in skills or []:
            if isinstance(item, str):
                code = item.strip()
            elif isinstance(item, dict):
                code = item.get("skill_code") or item.get("skillCode")
            else:
                code = None
            if code and str(code).strip() and str(code) not in codes:
                codes.append(str(code))
        return codes

    @staticmethod
    def _normalize_tools(tools: list[Any]) -> list[Any]:
        """GET profile 返回驼峰，PUT 需 tool_code；统一成 SDK 写入格式。"""
        normalized: list[Any] = []
        for item in tools or []:
            if isinstance(item, str):
                if item.strip():
                    normalized.append(item.strip())
            elif isinstance(item, dict):
                code = item.get("tool_code") or item.get("toolCode")
                if code:
                    entry: dict[str, Any] = {"tool_code": code}
                    tool_filter = item.get("tool_filter") or item.get("toolFilter")
                    if tool_filter:
                        entry["tool_filter"] = tool_filter
                    normalized.append(entry)
        return normalized

    async def bind_skill_via_profile(
        self, agent_code: str, skill_code: str, skill_name: str | None = None
    ) -> Any:
        """通过 profile 全量覆盖技能绑定（SDK 写后自动热更）。"""
        profile = await self.get_profile(agent_code)
        skills = self._skill_codes(profile.get("skills") or [])
        if skill_code not in skills:
            skills.append(skill_code)
        return await self.update_profile(agent_code, {"skills": skills})

    async def bind_skills_via_profile(
        self, agent_code: str, skill_codes: list[str]
    ) -> Any:
        """一次读写把多个技能绑定到同一 agent。"""
        profile = await self.get_profile(agent_code)
        skills = self._skill_codes(profile.get("skills") or [])
        for skill_code in skill_codes:
            if skill_code and skill_code not in skills:
                skills.append(skill_code)
        return await self.update_profile(agent_code, {"skills": skills})

    async def unbind_skill_via_profile(self, agent_code: str, skill_code: str) -> Any:
        profile = await self.get_profile(agent_code)
        skills = [
            s for s in self._skill_codes(profile.get("skills") or [])
            if s != skill_code
        ]
        return await self.update_profile(agent_code, {"skills": skills})

    async def bind_tool_via_profile(
        self,
        agent_code: str,
        tool_code: str,
        tool_filter: dict[str, Any] | None = None,
    ) -> Any:
        """通过 profile 全量覆盖工具绑定（SDK 写后自动热更）。"""
        profile = await self.get_profile(agent_code)
        tools = self._normalize_tools(profile.get("tools") or [])
        for index, item in enumerate(tools):
            code = item if isinstance(item, str) else item.get("tool_code")
            if code == tool_code:
                if tool_filter:
                    tools[index] = {"tool_code": tool_code, "tool_filter": tool_filter}
                return await self.update_profile(agent_code, {"tools": tools})
        tools.append(
            {"tool_code": tool_code, "tool_filter": tool_filter}
            if tool_filter else tool_code
        )
        return await self.update_profile(agent_code, {"tools": tools})

    async def unbind_tool_via_profile(self, agent_code: str, tool_code: str) -> Any:
        profile = await self.get_profile(agent_code)
        tools = [
            item for item in self._normalize_tools(profile.get("tools") or [])
            if (item if isinstance(item, str) else item.get("tool_code")) != tool_code
        ]
        return await self.update_profile(agent_code, {"tools": tools})
