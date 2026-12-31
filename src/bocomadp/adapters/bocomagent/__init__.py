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
    AgentConfigPort,
    AgentDirectoryPort,
    BootstrapPort,
    HitlStatusPort,
    RuntimeConfigPort,
    RuntimeSyncPort,
    RuntimeToolsPort,
    SessionContextPort,
    SkillHubPort,
    UserOrgPort,
    WorkspaceFilesPort,
)

__all__ = [
    "get_agent_config_policy",
    "get_agent_directory",
    "get_bootstrap",
    "get_hitl_status",
    "get_runtime_config",
    "get_runtime_sync",
    "get_runtime_tools",
    "get_session_context",
    "get_skill_hub",
    "get_user_org",
    "get_workspace_files",
    "register_session_auth_provider",
]


@lru_cache(maxsize=1)
def get_agent_directory() -> AgentDirectoryPort:
    from .ports.directory import BocomAgentDirectory

    return BocomAgentDirectory()


@lru_cache(maxsize=1)
def get_agent_config_policy() -> AgentConfigPort:
    from .config import BocomAgentConfigPolicy

    return BocomAgentConfigPolicy()


@lru_cache(maxsize=1)
def get_runtime_config() -> RuntimeConfigPort:
    from .ports.runtime_config import BocomAgentRuntimeConfig

    return BocomAgentRuntimeConfig()


@lru_cache(maxsize=1)
def get_hitl_status() -> HitlStatusPort:
    from .ports.hitl import BocomAgentHitlStatus

    return BocomAgentHitlStatus()


@lru_cache(maxsize=1)
def get_user_org() -> UserOrgPort:
    from .ports.user_org import BocomAgentUserOrg

    return BocomAgentUserOrg()


@lru_cache(maxsize=1)
def get_runtime_tools() -> RuntimeToolsPort:
    from .ports.runtime_tools import BocomAgentRuntimeTools

    return BocomAgentRuntimeTools()


@lru_cache(maxsize=1)
def get_runtime_sync() -> RuntimeSyncPort:
    from .ports.runtime_sync import BocomAgentRuntimeSync

    return BocomAgentRuntimeSync()


@lru_cache(maxsize=1)
def get_bootstrap() -> BootstrapPort:
    from .ports.bootstrap import BocomAgentBootstrap

    return BocomAgentBootstrap()


@lru_cache(maxsize=1)
def get_workspace_files() -> WorkspaceFilesPort:
    from .workspace.workspace_files import BocomAgentWorkspaceFiles

    return BocomAgentWorkspaceFiles()


@lru_cache(maxsize=1)
def get_session_context() -> SessionContextPort:
    from .ports.session_context import BocomAgentSessionContext

    return BocomAgentSessionContext()


@lru_cache(maxsize=1)
def get_skill_hub() -> SkillHubPort:
    from .ports.skill_hub import BocomAgentSkillHub

    return BocomAgentSkillHub()


def register_session_auth_provider() -> None:
    from .ports.session_context import register_session_auth_provider as _register

    _register()
