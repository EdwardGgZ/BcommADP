"""bocomagent 框架的 SPI 适配器实现。

复用本包现有的延迟工厂函数建立 ``端口协议 -> 实现`` 映射，不重复实现端口，
也不在模块导入期触发 SDK 加载。
"""

from __future__ import annotations

from typing import Any, Callable, TypeVar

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
from . import (
    get_agent_config_policy,
    get_agent_directory,
    get_bootstrap,
    get_hitl_status,
    get_runtime_config,
    get_runtime_sync,
    get_runtime_tools,
    get_session_context,
    get_skill_hub,
    get_user_org,
    get_workspace_files,
    register_session_auth_provider,
)

T = TypeVar("T")

_PORT_FACTORIES: dict[type[Any], Callable[[], Any]] = {
    AgentDirectoryPort: get_agent_directory,
    AgentConfigPort: get_agent_config_policy,
    RuntimeConfigPort: get_runtime_config,
    HitlStatusPort: get_hitl_status,
    UserOrgPort: get_user_org,
    RuntimeToolsPort: get_runtime_tools,
    RuntimeSyncPort: get_runtime_sync,
    SessionContextPort: get_session_context,
    SkillHubPort: get_skill_hub,
    WorkspaceFilesPort: get_workspace_files,
    BootstrapPort: get_bootstrap,
}


class BocomAgentAdapter:
    """``FrameworkAdapter`` 的 bocomagent 实现。"""

    name = "bocomagent"

    def resolve(self, port_type: type[T]) -> T:
        factory = _PORT_FACTORIES.get(port_type)
        if factory is None:
            raise KeyError(f"bocomagent 未实现端口 {getattr(port_type, '__name__', port_type)}")
        return factory()

    def register_session_auth_provider(self) -> None:
        register_session_auth_provider()
