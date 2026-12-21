"""``RuntimeToolsPort`` 的 bocomagent 实现。

把平台能力注册为 SDK local tool；注册后由框架触发 Agent 重建，
对运行态可见。管理面仍走平台 HTTP API。
"""

from __future__ import annotations

from typing import Any


class BocomAgentRuntimeTools:
    """基于 SDK runtime_control 的工具注册。"""

    async def register(
        self,
        name: str,
        func: Any,
        *,
        description: str,
        json_schema: dict[str, Any],
        agent_codes: list[str] | None = None,
    ) -> None:
        from bocomagent.runtime_control import register_tool

        await register_tool(
            name,
            func,
            description=description,
            json_schema=json_schema,
            agent_codes=agent_codes,
        )
