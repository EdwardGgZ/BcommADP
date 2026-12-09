"""bocomagent SDK 的端口实现。

本包是平台唯一允许 import ``bocomagent.*`` 的位置。业务层
（``bocomadp.products`` / ``bocomadp.services`` / ``runtime``）只通过本模块
导出的工厂函数获取端口实例。

所有工厂都延迟到首次调用时才 import SDK，保证平台在无 SDK 环境下
（如纯管理端测试）也能导入模块；实例本身无状态，用 ``lru_cache`` 复用。
"""

from __future__ import annotations

from functools import lru_cache

from ...sdk.ports import (
    AgentDirectoryPort,
    BootstrapPort,
    HitlStatusPort,
    MemoryPolicyPort,
    RuntimeConfigPort,
    RuntimeToolsPort,
    UserOrgPort,
)

__all__ = [
    "get_agent_directory",
    "get_bootstrap",
    "get_hitl_status",
    "get_memory_policy",
    "get_runtime_config",
    "get_runtime_tools",
    "get_user_org",
]


@lru_cache(maxsize=1)
def get_agent_directory() -> AgentDirectoryPort:
    from .directory import BocomAgentDirectory

    return BocomAgentDirectory()


@lru_cache(maxsize=1)
def get_memory_policy() -> MemoryPolicyPort:
    from .memory import BocomAgentMemoryPolicy

    return BocomAgentMemoryPolicy()


@lru_cache(maxsize=1)
def get_runtime_config() -> RuntimeConfigPort:
    from .runtime_config import BocomAgentRuntimeConfig

    return BocomAgentRuntimeConfig()


@lru_cache(maxsize=1)
def get_hitl_status() -> HitlStatusPort:
    from .hitl import BocomAgentHitlStatus

    return BocomAgentHitlStatus()


@lru_cache(maxsize=1)
def get_user_org() -> UserOrgPort:
    from .user_org import BocomAgentUserOrg

    return BocomAgentUserOrg()


@lru_cache(maxsize=1)
def get_runtime_tools() -> RuntimeToolsPort:
    from .runtime_tools import BocomAgentRuntimeTools

    return BocomAgentRuntimeTools()


@lru_cache(maxsize=1)
def get_bootstrap() -> BootstrapPort:
    from .bootstrap import BocomAgentBootstrap

    return BocomAgentBootstrap()
