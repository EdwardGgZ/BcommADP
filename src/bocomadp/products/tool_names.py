"""原平台工具名与当前平台工具名的映射（轻量模块，无 SDK 依赖）。"""
from __future__ import annotations

LEGACY_TOOL_ALIASES: dict[str, str] = {
    "通讯录查询": "contact_search",
    "contact_search": "contact_search",
    "物理系统负责人查询": "physical_contact_search",
    "physical_contact_search": "physical_contact_search",
    "外数查": "raw_request_tool",
    "通用外数查": "raw_request_tool",
    "raw_request_tool": "raw_request_tool",
    "汇率查询": "exchange_rate",
    "exchange_rate": "exchange_rate",
    "利率查询": "interest_rate",
    "interest_rate": "interest_rate",
    "行内搜索": "vector_search",
    "vector_search": "vector_search",
    "个人知识库搜索": "personal_search",
    "personal_search": "personal_search",
    "个人知识库全文检索": "personal_knowledge_request",
    "personal_knowledge_request": "personal_knowledge_request",
    "联网搜索": "online_search",
    "online_search": "online_search",
    "平台联网搜索": "platform_online_search",
    "platform_online_search": "platform_online_search",
    "平台知识检索": "platform_knowledge_search",
    "platform_knowledge_search": "platform_knowledge_search",
    "读取工具结果": "read_tool_result",
    "read_tool_result": "read_tool_result",
    "混合搜索": "cross_search",
    "跨知识搜索": "cross_search",
    "cross_search": "cross_search",
    "获取当前时间": "get_current_time",
    "get_current_time": "get_current_time",
    "回显": "echo",
    "echo": "echo",
    "图片解析": "view_image_tool",
    "view_image_tool": "view_image_tool",
}


def normalize_tool_name(name: str) -> str:
    """把原平台中文名/历史名归一为当前 ASCII 工具名；未知名称原样返回。"""
    text = str(name or "").strip()
    return LEGACY_TOOL_ALIASES.get(text, text)


