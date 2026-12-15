"""平台访问 SDK 能力的端口协议。

平台业务层只依赖本模块的 ``Protocol``，不直接 import 任何 ``bocomagent``
模块。更换框架时，只需在 ``bocomadp.adapters`` 下替换实现，业务代码不动。

端口分两类：
- 远程能力（manage API 等）：已有 HTTP 实现，见 ``bocomadp.sdk.manage_client``；
- 进程内能力（启动期配置、记忆策略、HITL 状态等）：只有框架同进程 API，
  实现放在 ``bocomadp.adapters.bocomagent``。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class AgentDirectoryPort(Protocol):
    """Agent 配置的读取与写入（含 profile 聚合配置）。"""

    async def get_profile(self, agent_code: str) -> dict[str, Any] | None:
        """读取 Agent profile；不存在返回 ``None``。"""
        ...

    async def save_profile(
        self,
        agent_code: str,
        payload: dict[str, Any],
        *,
        operator: str = "bocomadp",
    ) -> None:
        """保存 Agent profile。"""
        ...


@runtime_checkable
class MemoryPolicyPort(Protocol):
    """记忆策略配置。

    框架未暴露 HTTP 路由，只能同进程读写；实现必须保证写后运行态立即生效。
    """

    def get(self, agent_code: str) -> dict[str, Any] | None:
        """读取单个 Agent 的记忆策略。"""
        ...

    def list(self) -> dict[str, dict[str, Any]]:
        """读取全部策略，返回 ``{agent_code: policy}``。"""
        ...

    async def replace(self, policies: dict[str, dict[str, Any]]) -> None:
        """整体替换策略集合并触发热更。"""
        ...


@runtime_checkable
class RuntimeConfigPort(Protocol):
    """框架运行态配置（只读）。"""

    def faq_api_base_url(self) -> str:
        """知识检索服务地址；未配置返回空串。"""
        ...


@runtime_checkable
class HitlStatusPort(Protocol):
    """HITL 人机确认状态。"""

    def enabled(self) -> bool:
        """HITL 桥是否已装配。"""
        ...

    async def pending_status(self, tool_call_id: str) -> str:
        """待确认单状态；不存在或不可用时返回空串。"""
        ...


@runtime_checkable
class UserOrgPort(Protocol):
    """用户机构归属查询。"""

    async def branch_names(self, user_code: str) -> tuple[str, ...]:
        """返回用户归属部门的 ``branchName`` 集合。"""
        ...


@runtime_checkable
class RuntimeToolsPort(Protocol):
    """把平台能力注册为框架运行期工具。"""

    async def register(
        self,
        name: str,
        func: Any,
        *,
        description: str,
        json_schema: dict[str, Any],
        agent_codes: list[str] | None = None,
    ) -> None:
        """注册工具并可按 Agent 绑定。"""
        ...


@runtime_checkable
class BootstrapPort(Protocol):
    """框架装配自检。"""

    def patch_toolkit(self) -> None:
        """加载框架工具兼容层。"""
        ...

    def agent_factory_count(self) -> int:
        """返回已注册的 Agent 工厂数量。"""
        ...
