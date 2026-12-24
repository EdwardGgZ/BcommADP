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

    async def _is_local_tool(self, tool_code: str) -> bool:
        """判断工具码是否为运行期注册的本地函数工具。"""
        try:
            result = await self.client.list_local_tools()
        except Exception:  # noqa: BLE001 - 目录不可用时按 MCP 工具处理
            return False
        items = result.get("items", []) if isinstance(result, dict) else []
        return any(
            str(item.get("toolCode") or item.get("tool_code") or "") == tool_code
            for item in items
            if isinstance(item, dict)
        )

    async def bind(
        self,
        agent_code: str,
        tool_code: str,
        tool_name: str | None = None,
        tool_filter: dict[str, Any] | None = None,
    ) -> Any:
        from ..products.tool_names import normalize_tool_name
        from .agent_service import AgentService

        code = normalize_agent_code(agent_code)
        tool_code = normalize_tool_name(tool_code)
        if await self._is_local_tool(tool_code):
            service = AgentService(self.client)
            profile = await service.get_profile(code)
            current = list(
                (profile.get("agent") or {}).get("local_tools") or []
            )
            if tool_code not in current:
                current.append(tool_code)
            return await service.update_agent(code, {"local_tools": current})
        return await self.client.bind_tool_via_profile(
            code, tool_code, tool_filter
        )

    async def unbind(self, agent_code: str, tool_code: str) -> Any:
        from ..products.tool_names import normalize_tool_name
        from .agent_service import AgentService

        code = normalize_agent_code(agent_code)
        tool_code = normalize_tool_name(tool_code)
        if await self._is_local_tool(tool_code):
            service = AgentService(self.client)
            profile = await service.get_profile(code)
            current = list(
                (profile.get("agent") or {}).get("local_tools") or []
            )
            updated = [item for item in current if item != tool_code]
            return await service.update_agent(code, {"local_tools": updated})
        return await self.client.unbind_tool_via_profile(code, tool_code)

    async def list_bound(self, agent_code: str) -> Any:
        return await self.client.list_resources(
            "agent-tools", keyword=normalize_agent_code(agent_code)
        )
