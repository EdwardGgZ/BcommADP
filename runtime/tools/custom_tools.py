# -*- coding: utf-8 -*-
"""自定义 Python 函数工具（由 agents.yml 的 custom_tools 按名引用）。

【存放位置】
自定义工具 .py 统一放在 CUSTOM_TOOLS_DIR 指向的目录（.env：
CUSTOM_TOOLS_DIR=./src/tools，即本目录 bocom-starter/src/tools/）。
装载期扫描目录下（不递归）全部 .py 文件，注册其中 @tool 装饰的函数。

【引用方式】agents.yml 对应 Agent 条目——只写工具名（@tool 的 name）：
    custom_tools:
    - lookup_customer
    - query_order

【参数写法规范】LLM 靠函数签名 + docstring 自动推导参数 schema：
- 每个参数必须带类型注解（str/int/float/bool/list/dict，无注解的参数
  LLM 看不到）；
- 参数说明写进 docstring 的 Args: 段（LLM 判断传什么的依据）；
- 带默认值的参数 = 可选参数（不进 required）；
- 复杂结构用 @tool(name=..., description=..., parameters={JSON Schema}) 显式声明；
- 返回值建议注解为 str。

【热更说明】本目录下 .py 的修改不会触发热更（只有 agents.yml 改动才会
触发），改完函数需重启服务，或 touch 一下 agents.yml。
"""
from bocomagent.tools.local_tools.tool_decorator import get_tool_metadata, tool


@tool(name="lookup_customer", description="按手机号查询客户信息（示例）")
def lookup_customer(phone: str) -> str:
    """按手机号查询客户信息。

    Args:
        phone: 客户手机号，11 位数字
    """
    return f"客户 {phone}: 张三, VIP, 归属地 上海"


get_tool_metadata(lookup_customer)["display_name"] = "客户查询"

