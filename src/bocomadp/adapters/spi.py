"""框架适配器 SPI 契约与注册表。

平台业务层只依赖 ``bocomadp.sdk.ports`` 的端口协议与 ``bocomadp.adapters``
的门面；框架实现按 ``FrameworkAdapter`` 契约注册到本模块，由部署参数
``BOCOMADP_FRAMEWORK`` 选择唯一生效实现。

新增框架的步骤：
1. 实现 ``FrameworkAdapter``（通常用 ``REQUIRED_PORTS`` 到端口实例的映射）；
2. 调用 ``register_adapter(name, adapter)`` 完成注册与端口完整性校验；
3. 部署时设置 ``BOCOMADP_FRAMEWORK=<name>``。
"""

from __future__ import annotations

import os
import threading
from typing import Any, Protocol, TypeVar, runtime_checkable

from ..sdk.ports import (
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

DEFAULT_FRAMEWORK = "bocomagent"
FRAMEWORK_ENV = "BOCOMADP_FRAMEWORK"

#: 框架实现必须能够解析的全部端口协议。
REQUIRED_PORTS: tuple[type[Any], ...] = (
    AgentDirectoryPort,
    AgentConfigPort,
    RuntimeConfigPort,
    HitlStatusPort,
    UserOrgPort,
    RuntimeToolsPort,
    RuntimeSyncPort,
    SessionContextPort,
    SkillHubPort,
    WorkspaceFilesPort,
    BootstrapPort,
)

T = TypeVar("T")


@runtime_checkable
class FrameworkAdapter(Protocol):
    """框架适配器 SPI：按端口协议类型解析实现并提供装配钩子。"""

    name: str

    def resolve(self, port_type: type[T]) -> T:
        """返回该框架下 ``port_type`` 对应的端口实现。"""
        ...

    def register_session_auth_provider(self) -> None:
        """把请求级认证参数注入框架会话上下文（无此需求的框架可空实现）。"""
        ...


_adapters: dict[str, FrameworkAdapter] = {}
_lock = threading.Lock()


def configured_framework() -> str:
    """返回当前部署参数选择的框架名。"""
    return os.getenv(FRAMEWORK_ENV, DEFAULT_FRAMEWORK).strip().lower() or DEFAULT_FRAMEWORK


def register_adapter(name: str, adapter: FrameworkAdapter) -> None:
    """注册框架适配器，注册时即校验其能解析全部必需端口。"""
    key = name.strip().lower()
    if not key:
        raise ValueError("框架名不能为空")
    if not isinstance(adapter, FrameworkAdapter):
        raise TypeError(f"适配器 {key!r} 未实现 FrameworkAdapter 契约")
    for port_type in REQUIRED_PORTS:
        try:
            resolved = adapter.resolve(port_type)
        except Exception as exc:  # noqa: BLE001 - 统一包装为注册期错误
            raise ValueError(
                f"适配器 {key!r} 无法解析端口 {port_type.__name__}: {exc}"
            ) from exc
        if not isinstance(resolved, port_type):
            raise ValueError(
                f"适配器 {key!r} 的 {port_type.__name__} 实现类型不符"
            )
    with _lock:
        _adapters[key] = adapter


def get_adapter(name: str | None = None) -> FrameworkAdapter:
    """返回选中的框架适配器；未注册时立即失败并列出可用框架。"""
    key = (name if name is not None else configured_framework()).strip().lower()
    with _lock:
        adapter = _adapters.get(key)
        if adapter is None:
            available = ", ".join(sorted(_adapters))
            raise LookupError(
                f"未注册的框架适配器 {key!r}（{FRAMEWORK_ENV}）；可用框架: {available}"
            )
        return adapter


def available_adapters() -> tuple[str, ...]:
    """返回已注册框架名（排序）。"""
    with _lock:
        return tuple(sorted(_adapters))


def register_builtin() -> None:
    """注册内建 bocomagent 适配器；延迟 import 以避免 SDK 提前加载。"""
    from .bocomagent.adapter import BocomAgentAdapter

    register_adapter(DEFAULT_FRAMEWORK, BocomAgentAdapter())


def reset_adapters() -> None:
    """清空注册表并重新注册内建实现（供测试隔离）。"""
    with _lock:
        _adapters.clear()
    register_builtin()
