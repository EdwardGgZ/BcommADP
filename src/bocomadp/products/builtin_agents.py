"""平台内置智能体的配置供给。

``_agent-creator``（智能工作台/智能体工厂）在原平台是内置智能体，
SDK 侧默认没有该配置，导致前端创建会话时被 SDK 判为 unknown_agent。
这里通过 ``AgentDirectoryPort`` 幂等注册，作为平台配置供给的一部分，
早于 ``config.snapshot(order=400)`` 执行，确保本次启动即可读到。
"""

from __future__ import annotations

import logging

from ..adapters.bocomagent import get_agent_directory
from ..ids import AGENT_CREATOR_CODE

logger = logging.getLogger("bocomadp.builtin_agents")

AGENT_CODE = AGENT_CREATOR_CODE
AGENT_CONFIG: dict[str, object] = {
    "agent_name": "智能体工厂",
    "agent_type": "NORMAL",
    "description": "系统内置智能体工厂，负责帮助用户创建和管理智能体",
    "system_prompt": (
        "你是智能体工厂助手，负责把用户的一句话需求落成可用的智能体或编排应用。"
        "必须调用 create_agent_app 工具完成创建，不要只在对话中给出配置建议。"
        "单个成员时传 pattern_type=SINGLE_AGENT；多个协作成员时传给 "
        "pattern_type 留 AUTO 或显式指定 ROUTING / PIPELINE_SEQUENTIAL / "
        "PIPELINE_PARALLEL / PIPELINE_LOOP / MSGHUB / DEBATE / TODO_LIST，"
        "并给出每个成员的 name、description、system_prompt 及 main_agent_index。"
        "SUPERVISOR 与 GRAPH 依赖启动期预装配，不能通过配置创建。"
        "工具返回的 agent_code 与 intent_type 是平台生成结果，不要自行编造。"
    ),
    "status": 1,
    "is_default": 0,
}


async def ensure_builtin_agents() -> None:
    """幂等注册内置智能体；已存在时不覆盖用户的修改。"""
    directory = get_agent_directory()
    if await directory.get_profile(AGENT_CODE) is not None:
        return
    await directory.save_profile(AGENT_CODE, dict(AGENT_CONFIG), operator="bocomadp")
    logger.info("已注册内置智能体 %s", AGENT_CODE)
