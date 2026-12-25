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


SKILL_DISPLAY_NAMES: dict[str, str] = {
    "skill-creator": "技能创建指南",
    "knowledge-search-connector": "行内知识检索",
    "leave-management": "请假管理",
    "valuation-analysis": "估值分析",
    "market-quote": "行情查询",
}

TOOL_DISPLAY_NAMES: dict[str, str] = {
    "platform_knowledge_search": "平台知识检索",
    "platform_online_search": "平台联网搜索",
    "create_agent_app": "创建智能体应用",
    "platform_list_skill_hub": "搜索技能市场",
    "platform_get_skill_hub": "查看技能市场详情",
    "platform_install_skill": "安装技能",
    "platform_create_skill": "创建私有技能",
    "platform_list_skills": "查看我的技能",
    "platform_get_skill": "读取技能内容",
    "platform_bind_skill": "绑定技能到智能体",
    "platform_list_agents": "查询智能体列表",
    "platform_get_agent": "查看智能体详情",
    "platform_update_agent": "更新智能体",
    "platform_list_tools_for_agent": "查看智能体工具",
    "platform_set_agent_tools": "设置智能体工具",
    "platform_ops_list_agents": "排障查询智能体列表",
    "platform_ops_get_agent_profile": "排障查看智能体配置",
    "platform_ops_get_session_errors": "排障查询会话错误",
    "platform_ops_get_agent_alerts": "排障查询告警指标",
    "platform_ops_get_runtime_status": "排障查看运行状态",
    "platform_ops_search_runbook": "检索排障手册",
    "cross_search": "混合搜索",
    "list_l2_graphs": "查看编排图列表",
    "run_l2_graph": "执行编排图",
    "read_context_archive": "读取历史归档",
    "read_tool_result": "读取工具输出",
    "list_available_skills": "可用技能列表",
    "load_skill_detail": "加载技能详情",
}


def skill_display_name(skill_code: str) -> str:
    """技能中文展示名；未登记的技能回退技能码。"""
    code = str(skill_code or "").strip()
    return SKILL_DISPLAY_NAMES.get(code, code)


def tool_display_name(tool_code: str) -> str:
    """工具中文展示名；未登记的工具回退工具码。"""
    code = str(tool_code or "").strip()
    return TOOL_DISPLAY_NAMES.get(code, code)


def set_tool_display_name(func: object, display_name: str) -> None:
    """写入 SDK 本地工具元数据展示名（不改调用名/README 描述）。"""
    try:
        meta = getattr(func, "_tool_metadata", None)
        if not isinstance(meta, dict):
            meta = {}
            setattr(func, "_tool_metadata", meta)
        meta["display_name"] = display_name
    except Exception:  # noqa: BLE001 - 元数据缺失不影响工具执行
        pass
