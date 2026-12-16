"""平台能力注册为 SDK 运行期工具。

管理面仍走平台 HTTP API；运行面把 agent 真正需要调用的能力注册为
框架 local tool，由 ``RuntimeToolsPort`` 触发 Agent 重建，对运行态可见。
"""

from __future__ import annotations

import logging
from typing import Any

from ..adapters.bocomagent import get_runtime_tools
from ..ids import AGENT_CREATOR_CODE
from ..services.search_service import SearchService

logger = logging.getLogger("bocomadp.agent_tools")

TOOL_NAME = "platform_knowledge_search"
ONLINE_SEARCH_TOOL_NAME = "platform_online_search"

KNOWLEDGE_SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "检索关键词或问题"},
    },
    "required": ["query"],
}

ONLINE_SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "联网检索关键词或问题"},
        "top_k": {"type": "integer", "description": "返回结果条数，默认 5"},
    },
    "required": ["query"],
}


def _search_service() -> SearchService:
    return SearchService()


async def knowledge_search(query: str) -> dict[str, Any]:
    """检索平台知识库，返回命中片段与来源信息。"""
    return await _search_service().search_knowledge(query)


async def online_search(query: str, top_k: int = 5) -> dict[str, Any]:
    """联网检索外部信息，返回标题、链接与摘要。"""
    return await _search_service().search_online(query, top_k=top_k)


async def register_platform_tools(agent_codes: list[str] | None = None) -> None:
    """把平台运行期工具注册进框架并绑定到内置智能体。"""
    from .agent_factory import (
        CREATE_AGENT_APP_SCHEMA,
        TOOL_NAME as CREATE_APP_TOOL_NAME,
        create_agent_app,
    )
    from .agent_manage_tools import TOOL_SPECS as AGENT_MANAGE_TOOL_SPECS
    from .skill_tools import TOOL_SPECS as SKILL_TOOL_SPECS

    targets = agent_codes or [AGENT_CREATOR_CODE]
    runtime_tools = get_runtime_tools()
    await runtime_tools.register(
        TOOL_NAME,
        knowledge_search,
        description="检索平台知识库（知识服务平台混合检索），返回命中片段与来源信息",
        json_schema=KNOWLEDGE_SEARCH_SCHEMA,
        agent_codes=targets,
    )
    await runtime_tools.register(
        ONLINE_SEARCH_TOOL_NAME,
        online_search,
        description=(
            "联网检索外部信息，返回标题、链接与摘要；"
            "服务未配置时返回不可用提示"
        ),
        json_schema=ONLINE_SEARCH_SCHEMA,
        agent_codes=targets,
    )
    await runtime_tools.register(
        CREATE_APP_TOOL_NAME,
        create_agent_app,
        description=(
            "按一句话需求创建智能体或编排应用：单成员创建单智能体，"
            "多成员自动或按 pattern_type 选择 SDK 可执行编排模式，"
            "并自动创建成员智能体与意图映射"
        ),
        json_schema=CREATE_AGENT_APP_SCHEMA,
        agent_codes=[AGENT_CREATOR_CODE],
    )
    for name, func, description, schema in SKILL_TOOL_SPECS:
        await runtime_tools.register(
            name,
            func,
            description=description,
            json_schema=schema,
            agent_codes=[AGENT_CREATOR_CODE],
        )
    for name, func, description, schema in AGENT_MANAGE_TOOL_SPECS:
        await runtime_tools.register(
            name,
            func,
            description=description,
            json_schema=schema,
            agent_codes=[AGENT_CREATOR_CODE],
        )
    registered = [
        TOOL_NAME,
        ONLINE_SEARCH_TOOL_NAME,
        CREATE_APP_TOOL_NAME,
        *(spec[0] for spec in SKILL_TOOL_SPECS),
        *(spec[0] for spec in AGENT_MANAGE_TOOL_SPECS),
    ]
    logger.info("已注册 SDK 平台工具 %s", " / ".join(registered))
