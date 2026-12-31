"""框架适配层（SPI 门面）。

业务层只依赖 ``bocomadp.sdk.ports`` 的端口协议与本模块导出的门面函数，
不直接 import 具体框架子包。框架实现按 ``FrameworkAdapter`` 契约注册到
``bocomadp.adapters.spi``，由部署参数 ``BOCOMADP_FRAMEWORK`` 选择唯一实现；
更换框架时新增适配器并切换配置，业务代码不动。
"""

from __future__ import annotations

from ..sdk.ports import (
    AgentConfigPort,
    AgentDirectoryPort,
    BootstrapPort,
    HitlStatusPort,
    KnowledgePort,
    RuntimeConfigPort,
    RuntimeSyncPort,
    RuntimeToolsPort,
    SessionContextPort,
    SkillHubPort,
    UserOrgPort,
    WorkspaceFilesPort,
)
from .spi import (
    DEFAULT_FRAMEWORK,
    FRAMEWORK_ENV,
    REQUIRED_PORTS,
    FrameworkAdapter,
    available_adapters,
    configured_framework,
    get_adapter,
    register_adapter,
    register_builtin,
    reset_adapters,
)

register_builtin()

__all__ = [
    "DEFAULT_FRAMEWORK",
    "FRAMEWORK_ENV",
    "REQUIRED_PORTS",
    "FrameworkAdapter",
    "available_adapters",
    "configured_framework",
    "get_adapter",
    "get_agent_config_policy",
    "get_agent_directory",
    "get_bootstrap",
    "get_hitl_status",
    "get_knowledge_port",
    "get_runtime_config",
    "get_runtime_sync",
    "get_runtime_tools",
    "get_session_context",
    "get_skill_hub",
    "get_user_org",
    "get_workspace_files",
    "register_adapter",
    "register_session_auth_provider",
    "reset_adapters",
]


def get_agent_directory() -> AgentDirectoryPort:
    return get_adapter().resolve(AgentDirectoryPort)


def get_agent_config_policy() -> AgentConfigPort:
    return get_adapter().resolve(AgentConfigPort)


def get_runtime_config() -> RuntimeConfigPort:
    return get_adapter().resolve(RuntimeConfigPort)


def get_hitl_status() -> HitlStatusPort:
    return get_adapter().resolve(HitlStatusPort)


def get_user_org() -> UserOrgPort:
    return get_adapter().resolve(UserOrgPort)


def get_runtime_tools() -> RuntimeToolsPort:
    return get_adapter().resolve(RuntimeToolsPort)


def get_runtime_sync() -> RuntimeSyncPort:
    return get_adapter().resolve(RuntimeSyncPort)


def get_session_context() -> SessionContextPort:
    return get_adapter().resolve(SessionContextPort)


def get_skill_hub() -> SkillHubPort:
    return get_adapter().resolve(SkillHubPort)


def get_workspace_files() -> WorkspaceFilesPort:
    return get_adapter().resolve(WorkspaceFilesPort)


def get_bootstrap() -> BootstrapPort:
    return get_adapter().resolve(BootstrapPort)


def register_session_auth_provider() -> None:
    get_adapter().register_session_auth_provider()


def get_knowledge_port() -> KnowledgePort:
    """按 ``capabilities`` 的 ``knowledge`` 后端解析自定义知识库实现。"""
    from ..capabilities import get_backend
    from .knowledge import PlatformKnowledgePort

    backend = get_backend("knowledge")
    if backend == "platform":
        return PlatformKnowledgePort()
    raise LookupError(f"未注册的知识库后端 {backend!r}")
