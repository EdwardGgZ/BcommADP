"""企业工具与项目工具注册、工具名归一。

注册为 SDK 运行期本地工具（catalog-only，不自动绑定），由各智能体通过
``local_tools`` 显式绑定，与平台工具目录/绑定链路一致。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from ..tool_names import LEGACY_TOOL_ALIASES, normalize_tool_name
from .tools.contact_search import _contact_search_tool_impl
from .tools.exchange_rate import _exchange_rate_tool_impl
from .tools.interest_rate import _interest_rate_tool_impl
from .tools.online_search import _online_search_tool_impl
from .tools.personal_knowledge_request import _personal_knowledge_request_tool_impl
from .tools.personal_search import _personal_search_tool_impl
from .tools.physical_contact_search import _physical_contact_search_tool_impl
from .tools.raw_request import _raw_request_tool_impl
from .tools.vector_search import _vector_search_tool_impl

# 原平台工具名（中文/旧英文）→ 当前注册的 ASCII 工具名。
async def get_current_time() -> str:
    """获取当前日期与时间（本地时区）。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


async def echo(text: str) -> str:
    """原样回显输入文本。

    Args:
        text: 需要回显的文本
    """
    return str(text)


#: (canonical tool_code, callable, description, display_name)
ENTERPRISE_TOOL_SPECS: tuple[tuple[str, Any, str, str], ...] = (
    (
        "contact_search",
        _contact_search_tool_impl,
        "通讯录查询：按姓名/手机号/邮箱/机构等条件查询企业通讯录员工信息",
        "通讯录查询",
    ),
    (
        "physical_contact_search",
        _physical_contact_search_tool_impl,
        "物理系统负责人查询：按系统关键词查询行内物理系统负责人联系方式",
        "物理系统负责人查询",
    ),
    (
        "raw_request_tool",
        _raw_request_tool_impl,
        "外数查：按 intent 匹配联机接口并发送 POST 查询外部企业/工商/涉诉等数据",
        "外数查",
    ),
    (
        "exchange_rate",
        _exchange_rate_tool_impl,
        "汇率查询：查询指定币种的购汇、购钞、结汇、结钞兑换金额",
        "汇率查询",
    ),
    (
        "interest_rate",
        _interest_rate_tool_impl,
        "利率查询：查询人民币/外币存款利率或人民币贷款利率",
        "利率查询",
    ),
    (
        "vector_search",
        _vector_search_tool_impl,
        "行内搜索：检索行内政策、制度、产品、流程、FAQ、履职等知识",
        "行内搜索",
    ),
    (
        "online_search",
        _online_search_tool_impl,
        "联网搜索：搜索公开互联网信息",
        "联网搜索",
    ),
    (
        "personal_search",
        _personal_search_tool_impl,
        "个人知识库搜索：按知识空间代码在指定空间内精准检索",
        "个人知识库搜索",
    ),
    (
        "personal_knowledge_request",
        _personal_knowledge_request_tool_impl,
        "个人知识库全文检索：查询知识库文档列表并获取文件链接",
        "个人知识库全文检索",
    ),
)

PROJECT_TOOL_SPECS: tuple[tuple[str, Any, str, str], ...] = (
    ("get_current_time", get_current_time, "获取当前日期与时间", "获取当前时间"),
    ("echo", echo, "原样回显输入文本", "回显"),
)


def _attach_display_name(func: Any, display_name: str) -> None:
    """把中文展示名写入 SDK 工具元数据（不改调用名/模型可见 ASCII 名）。"""
    try:
        meta = getattr(func, "_tool_metadata", None)
        if not isinstance(meta, dict):
            meta = {}
            setattr(func, "_tool_metadata", meta)
        meta["display_name"] = display_name
    except Exception:  # noqa: BLE001 - 元数据缺失不影响工具执行
        pass


async def register_enterprise_tools(runtime_tools: Any) -> list[str]:
    """注册全部企业/项目工具为 SDK 本地工具（仅登记，按需绑定到智能体）。"""
    registered: list[str] = []
    for name, func, description, display in (
        *PROJECT_TOOL_SPECS,
        *ENTERPRISE_TOOL_SPECS,
    ):
        _attach_display_name(func, display)
        await runtime_tools.register(
            name,
            func,
            description=description,
            json_schema=None,
        )
        registered.append(name)
    return registered


__all__ = [
    "ENTERPRISE_TOOL_SPECS",
    "LEGACY_TOOL_ALIASES",
    "PROJECT_TOOL_SPECS",
    "normalize_tool_name",
    "register_enterprise_tools",
]
