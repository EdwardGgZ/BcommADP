"""平台侧工具服务。"""

from __future__ import annotations

from typing import Any

from ..ids import normalize_agent_code
from ..sdk.manage_client import ManageClient


class ToolService:
    """通过 manage 资源操作 MCP 工具与 Agent 绑定。

    绑定写必须走 agents/{code}/profile：SDK 的 _SCOPE_BY_RESOURCE 未登记
    agent-tools，单独写该资源不触发运行态热更新。
    """

    def __init__(self, client: ManageClient) -> None:
        self.client = client

    async def list_tools(self, keyword: str | None = None) -> Any:
        return await self.client.list_resources("tools", keyword=keyword)

    async def list_local_tools(self, keyword: str | None = None) -> Any:
        return await self.client.list_resources(
            "tool-display-names", keyword=keyword
        )

    async def bind(
        self,
        agent_code: str,
        tool_code: str,
        tool_name: str | None = None,
        tool_filter: dict[str, Any] | None = None,
    ) -> Any:
        return await self.client.bind_tool_via_profile(
            normalize_agent_code(agent_code),
            tool_code,
            tool_filter,
        )

    async def unbind(self, agent_code: str, tool_code: str) -> Any:
        return await self.client.unbind_tool_via_profile(
            normalize_agent_code(agent_code), tool_code
        )

    async def list_bound(self, agent_code: str) -> Any:
        return await self.client.list_resources(
            "agent-tools", keyword=normalize_agent_code(agent_code)
        )
