"""平台内置智能体的配置供给。

``_agent-creator``（智能工作台/智能体工厂）在原平台是内置智能体，
SDK 侧默认没有该配置，导致前端创建会话时被 SDK 判为 unknown_agent。
这里通过 ``AgentDirectoryPort`` 幂等注册，作为平台配置供给的一部分，
早于 ``config.snapshot(order=400)`` 执行，确保本次启动即可读到。
"""

from __future__ import annotations

import logging

from ..adapters.bocomagent import get_agent_directory

logger = logging.getLogger("bocomadp.builtin_agents")

AGENT_CODE = "_agent-creator"
AGENT_CONFIG: dict[str, object] = {
    "agent_name": "智能体工厂",
    "agent_type": "NORMAL",
    "description": "系统内置智能体工厂，负责帮助用户创建和管理智能体",
    "system_prompt": "你是智能体工厂助手，负责帮助用户创建和管理智能体。",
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
