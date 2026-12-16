"""K8s 沙箱 Workspace 适配（对齐原平台，不改 SDK whl）。

SDK 1.3.1 的 ``workspace_runtime`` 仅内置 ``local|docker|e2b|opentrek|
opentrek_http`` 后端。平台当前按原平台方案使用 ``agentscope.workspace``
的 :class:`K8sWorkspace` / :class:`K8sWorkspaceManager` 提供 K8s Pod 隔离：

- 扩展 SDK ``workspace_spec`` 的合法后端集合，允许 Agent 配置
  ``workspace.backend = k8s`` 并持久化；
- 包装 ``workspace_toolkit.build_workspace_toolkit``：遇到 ``k8s`` 后端时
  以内部 ``local`` 分支走同一套 toolkit 装配流程，仅把后端获取替换为
  :class:`K8sWorkspaceManager`；技能部署、工具注册与目录提示全部复用 SDK
  现有实现；
- 后续切换 SDK 原生 OpenTrek 方案时，只需移除本适配并改配置后端。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("bocomadp.adapters.workspace_k8s")

_ISOLATION_POLICY = {
    "session": "PER_SESSION",
    "user": "PER_USER",
    "agent": "PER_AGENT",
}


def _env(name: str, default: str = "") -> str:
    return (os.getenv(f"ADP_K8S_{name}") or default).strip()


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


@dataclass(frozen=True)
class K8sWorkspaceConfig:
    kubeconfig: str
    namespace: str
    image: str
    image_pull_policy: str
    cpu_request: str
    cpu_limit: str
    memory_request: str
    memory_limit: str
    storage_class: str | None
    storage_size: str
    delete_pvc_on_close: bool
    ttl: float
    sweep_interval: float
    extra_pip: tuple[str, ...]
    isolation: str

    def resources(self) -> dict[str, Any]:
        requests: dict[str, str] = {}
        limits: dict[str, str] = {}
        if self.cpu_request:
            requests["cpu"] = self.cpu_request
        if self.memory_request:
            requests["memory"] = self.memory_request
        if self.cpu_limit:
            limits["cpu"] = self.cpu_limit
        if self.memory_limit:
            limits["memory"] = self.memory_limit
        result: dict[str, Any] = {}
        if requests:
            result["requests"] = requests
        if limits:
            result["limits"] = limits
        return result

    @classmethod
    def from_env(cls) -> "K8sWorkspaceConfig":
        kubeconfig = _env("KUBECONFIG") or os.getenv("KUBECONFIG", "").strip()
        extra_pip = tuple(
            item.strip() for item in _env("EXTRA_PIP").split(",") if item.strip()
        )
        return cls(
            kubeconfig=kubeconfig,
            namespace=_env("NAMESPACE", "agentscope") or "agentscope",
            image=_env("IMAGE", "python:3.11-slim") or "python:3.11-slim",
            image_pull_policy=_env("IMAGE_PULL_POLICY", "IfNotPresent")
            or "IfNotPresent",
            cpu_request=_env("RESOURCES_CPU_REQUEST", "500m"),
            cpu_limit=_env("RESOURCES_CPU_LIMIT", "500m"),
            memory_request=_env("RESOURCES_MEM_REQUEST", "1Gi"),
            memory_limit=_env("RESOURCES_MEM_LIMIT", "1Gi"),
            storage_class=_env("STORAGE_CLASS") or None,
            storage_size=_env("STORAGE_SIZE", "10Gi") or "10Gi",
            delete_pvc_on_close=_env_bool("DELETE_PVC_ON_CLOSE", False),
            ttl=_env_float("TTL", 1800.0),
            sweep_interval=_env_float("SWEEP_INTERVAL", 300.0),
            extra_pip=extra_pip,
            isolation=(os.getenv("WORKSPACE_ISOLATION", "session") or "session")
            .strip()
            .lower(),
        )

    def validate(self) -> None:
        if not self.kubeconfig:
            raise ValueError(
                "WORKSPACE_BACKEND=k8s 需要设置 ADP_K8S_KUBECONFIG（kubeconfig 路径）"
            )


_manager: Any = None
_manager_config: K8sWorkspaceConfig | None = None


def _manager_for_config() -> Any:
    global _manager, _manager_config
    config = K8sWorkspaceConfig.from_env()
    if _manager is not None and _manager_config == config:
        return _manager
    config.validate()
    from agentscope.app.workspace_manager import (
        IsolationPolicy,
        K8sWorkspaceManager,
    )

    policy_name = _ISOLATION_POLICY.get(config.isolation, "PER_SESSION")
    policy = getattr(IsolationPolicy, policy_name)
    _manager = K8sWorkspaceManager(
        isolation=policy,
        kubeconfig=config.kubeconfig,
        namespace=config.namespace,
        image=config.image,
        image_pull_policy=config.image_pull_policy,
        resources=config.resources(),
        storage_class=config.storage_class,
        storage_size=config.storage_size,
        delete_pvc_on_close=config.delete_pvc_on_close,
        extra_pip=list(config.extra_pip) or None,
        ttl=config.ttl,
        sweep_interval=config.sweep_interval,
    )
    _manager_config = config
    logger.info(
        "[WorkspaceK8s] initialized namespace=%s isolation=%s image=%s",
        config.namespace,
        config.isolation,
        config.image,
    )
    return _manager


def derived_workspace_id(
    *, user_id: str, agent_code: str, session_id: str, isolation: str
) -> str:
    """与 SDK 一致的隔离键推导，保证跨请求复用同一 K8s 工作区。"""
    from bocomagent.workspace_runtime.context import WorkspaceContext
    from bocomagent.workspace_runtime.isolation import derive_workspace_id

    ctx = WorkspaceContext(
        user_id=user_id or "anonymous",
        session_id=session_id or "",
        agent_code=agent_code or "",
    )
    return derive_workspace_id(ctx, isolation)


async def get_k8s_workspace(
    *,
    user_id: str,
    agent_code: str,
    session_id: str,
    isolation: str = "session",
) -> Any:
    """获取（必要时创建）会话对应的 K8s 沙箱并完成初始化。"""
    manager = _manager_for_config()
    workspace_id = derived_workspace_id(
        user_id=user_id,
        agent_code=agent_code,
        session_id=session_id,
        isolation=isolation,
    )
    return await manager.get_workspace(
        user_id or "anonymous",
        agent_code or "agent",
        session_id or "",
        workspace_id,
    )


async def close_k8s_workspaces() -> None:
    global _manager, _manager_config
    manager = _manager
    _manager = None
    _manager_config = None
    if manager is not None:
        try:
            await manager.close_all()
        except Exception as exc:  # noqa: BLE001 - 关闭失败不影响退出
            logger.warning("[WorkspaceK8s] close_all failed: %s", exc)


def reset_k8s_manager() -> None:
    """测试用：重置管理器单例。"""
    global _manager, _manager_config
    _manager = None
    _manager_config = None


def install_k8s_workspace_support() -> None:
    """让 SDK workspace 管线接受 ``backend=k8s`` 并交由 K8sWorkspace 执行。

    幂等；只在适配层包装后端获取，不改 SDK 路由、中间件或装配时序。
    """
    from bocomagent.config_runtime.spec import workspace_spec
    from bocomagent.executor.factory import workspace_toolkit
    from bocomagent.executor.factory.workspace_toolkit import (
        WorkspaceToolkitResult,
    )
    from bocomagent.config_runtime.spec.workspace_spec import WorkspaceSpec
    from bocomagent.workspace_runtime.backends.as_workspace_backend import (
        WorkspaceHandle,
    )

    if "k8s" not in workspace_spec._VALID_BACKENDS:
        workspace_spec._VALID_BACKENDS = frozenset(
            set(workspace_spec._VALID_BACKENDS) | {"k8s"}
        )

    if getattr(workspace_toolkit.build_workspace_toolkit, "_bocomadp_k8s", False):
        return

    original_build = workspace_toolkit.build_workspace_toolkit
    original_acquire = workspace_toolkit.acquire_as_workspace

    async def acquire_with_k8s(ctx: Any, ws_spec: Any) -> Any:
        k8s_options = (
            ws_spec.options.get("k8s")
            if isinstance(ws_spec.options, dict)
            else None
        )
        if ws_spec.backend == "local" and k8s_options is not None:
            ws = await get_k8s_workspace(
                user_id=str(getattr(ctx, "user_id", "") or ""),
                agent_code=str(getattr(ctx, "agent_code", "") or ""),
                session_id=str(getattr(ctx, "session_id", "") or ""),
                isolation=ws_spec.isolation,
            )
            return WorkspaceHandle(
                backend="k8s",
                workspace=ws,
                workspace_id=getattr(ws, "workspace_id", ""),
                workdir=str(getattr(ws, "workdir", "/workspace") or "/workspace"),
                instructions=await ws.get_instructions(),
            )
        return await original_acquire(ctx, ws_spec)

    async def build_with_k8s(
        skill_codes: list[str],
        agent_code: str,
        ctx: Any,
        ws_spec: WorkspaceSpec,
    ) -> WorkspaceToolkitResult:
        if ws_spec.backend == "k8s":
            local_spec = WorkspaceSpec(
                enabled=True,
                backend="local",
                isolation=ws_spec.isolation,
                options={"k8s": dict(ws_spec.options or {})},
            )
            return await original_build(
                skill_codes, agent_code, ctx, local_spec
            )
        return await original_build(skill_codes, agent_code, ctx, ws_spec)

    setattr(build_with_k8s, "_bocomadp_k8s", True)
    workspace_toolkit.acquire_as_workspace = acquire_with_k8s
    workspace_toolkit.build_workspace_toolkit = build_with_k8s

    try:
        from .k8s_exec_patch import apply_k8s_exec_patch

        apply_k8s_exec_patch()
    except Exception as exc:  # noqa: BLE001 - 补丁失败降级为告警
        logger.warning("[WorkspaceK8s] apply k8s exec patch failed: %s", exc)
    logger.info("[WorkspaceK8s] SDK workspace runtime patched for backend=k8s")
