"""平台能力注册为 SDK 运行期工具。

管理面仍走平台 HTTP API；运行面把 agent 真正需要调用的能力注册为
框架 local tool，由 ``RuntimeToolsPort`` 触发 Agent 重建，对运行态可见。
"""

from __future__ import annotations

import logging
from typing import Any

from ..adapters.bocomagent import get_runtime_tools, get_session_context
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
    return await _search_service().search_knowledge(
        query, user_code=get_session_context().user_id()
    )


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

    from .tool_names import set_tool_display_name, tool_display_name

    targets = agent_codes or [AGENT_CREATOR_CODE]
    runtime_tools = get_runtime_tools()
    for name, func in (
        (TOOL_NAME, knowledge_search),
        (ONLINE_SEARCH_TOOL_NAME, online_search),
    ):
        set_tool_display_name(func, tool_display_name(name))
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
    set_tool_display_name(create_agent_app, tool_display_name(CREATE_APP_TOOL_NAME))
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
        set_tool_display_name(func, tool_display_name(name))
        await runtime_tools.register(
            name,
            func,
            description=description,
            json_schema=schema,
            agent_codes=[AGENT_CREATOR_CODE],
        )
    for name, func, description, schema in AGENT_MANAGE_TOOL_SPECS:
        set_tool_display_name(func, tool_display_name(name))
        await runtime_tools.register(
            name,
            func,
            description=description,
            json_schema=schema,
            agent_codes=[AGENT_CREATOR_CODE],
        )
    from .cross_search import (
        CROSS_SEARCH_SCHEMA,
        TOOL_DISPLAY_NAME as CROSS_SEARCH_DISPLAY_NAME,
        TOOL_NAME as CROSS_SEARCH_TOOL_NAME,
        cross_search,
    )
    from .enterprise_tools.registration import register_enterprise_tools

    set_tool_display_name(cross_search, CROSS_SEARCH_DISPLAY_NAME)
    await runtime_tools.register(
        CROSS_SEARCH_TOOL_NAME,
        cross_search,
        description=(
            "跨知识搜索：按智能体配置和引用空间混合检索行内知识，"
            "返回归一化后的知识片段"
        ),
        json_schema=CROSS_SEARCH_SCHEMA,
    )
    enterprise_tools = await register_enterprise_tools(runtime_tools)
    registered = [
        TOOL_NAME,
        ONLINE_SEARCH_TOOL_NAME,
        CREATE_APP_TOOL_NAME,
        CROSS_SEARCH_TOOL_NAME,
        *(spec[0] for spec in SKILL_TOOL_SPECS),
        *(spec[0] for spec in AGENT_MANAGE_TOOL_SPECS),
        *enterprise_tools,
    ]
    _register_session_auth_provider()
    logger.info("已注册 SDK 平台工具 %s", " / ".join(registered))


def _register_session_auth_provider() -> None:
    """把请求级 guwpToken 透传到 SDK 会话参数，供企业工具认证头读取。"""
    from ..adapters.bocomagent import register_session_auth_provider

    try:
        register_session_auth_provider()
    except Exception:  # noqa: BLE001 - 认证参数扩展失败不影响平台工具注册
        logger.warning("注册企业工具认证会话参数提供者失败", exc_info=True)
