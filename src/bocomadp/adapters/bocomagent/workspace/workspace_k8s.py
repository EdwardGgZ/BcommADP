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

from ..concurrency import session_targets
from ..concurrency.concurrency_target import (
    TARGET_AGENT,
    TARGET_ORCHESTRATION,
    current_orchestration_target,
    owner_key,
    workspace_owner_key,
)

logger = logging.getLogger("bocomadp.adapters.workspace_k8s")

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
    shared_pvc_access_mode: str
    max_active_pods: int
    pool_idle_ttl: float
    redis_host: str
    redis_port: int
    redis_password: str = ""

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
            shared_pvc_access_mode=_env(
                "SHARED_PVC_ACCESS_MODE", "ReadWriteMany"
            ),
            max_active_pods=int(_env("MAX_ACTIVE_PODS", "1") or "1"),
            pool_idle_ttl=_env_float("POOL_IDLE_TTL", 7200.0),
            redis_host=os.getenv("REDIS_HOST", "localhost").strip(),
            redis_port=int(os.getenv("REDIS_PORT", "6379")),
            redis_password=os.getenv("REDIS_PASSWORD", "") or "",
        )

    def validate(self) -> None:
        if not self.kubeconfig:
            raise ValueError(
                "WORKSPACE_BACKEND=k8s 需要设置 ADP_K8S_KUBECONFIG（kubeconfig 路径）"
            )


_manager: Any = None
_manager_config: Any = None
LOCAL_DOCKER_BACKEND = "local_docker"
_ADAPTER_BACKENDS = frozenset({"k8s", LOCAL_DOCKER_BACKEND})


def _configured_workspace_backend() -> str:
    return (
        (os.getenv("WORKSPACE_BACKEND", "k8s") or "k8s").strip().lower()
    )


def _effective_workspace_backend(marker: str) -> str:
    """环境配置的后端优先，环境未启用适配器后端时沿用 agent 配置声明。"""
    configured = _configured_workspace_backend()
    if configured in _ADAPTER_BACKENDS:
        return configured
    return marker if marker in _ADAPTER_BACKENDS else "k8s"


def _manager_for_config(backend: str | None = None) -> Any:
    global _manager, _manager_config
    selected = (backend or _configured_workspace_backend()).strip().lower()
    if selected not in _ADAPTER_BACKENDS:
        selected = "k8s"
    if selected == LOCAL_DOCKER_BACKEND:
        from .local_docker_workspace import (
            LocalDockerConfig,
            LocalDockerPoolManager,
        )

        local_config = LocalDockerConfig.from_env()
        marker = (selected, local_config)
        if _manager is not None and _manager_config == marker:
            return _manager
        local_config.validate()
        _manager = LocalDockerPoolManager(
            image=local_config.image,
            gateway_port=local_config.gateway_port,
            max_active_pods=local_config.max_active_pods,
            pool_idle_ttl=local_config.pool_idle_ttl,
            sweep_interval=local_config.sweep_interval,
            redis_host=local_config.redis_host,
            redis_port=local_config.redis_port,
            redis_password=local_config.redis_password,
            scope=local_config.scope,
        )
        _manager_config = marker
        logger.info(
            "[WorkspaceLocalDocker] pool manager initialized image=%s "
            "pool=%d",
            local_config.image,
            local_config.max_active_pods,
        )
        return _manager

    config = K8sWorkspaceConfig.from_env()
    marker = (selected, config)
    if _manager is not None and _manager_config == marker:
        return _manager
    config.validate()
    from .shared_pvc_workspace import SharedPvcK8sWorkspaceManager

    # 移植原平台共享 PVC 方案：per (user, agent) 一块 RWX PVC，
    # 池化 Pod 按 hash(session_id) 路由，会话以 sessions/{sid}/ 子目录隔离。
    # manager 内部强制 PER_SESSION，workspace_id 由调用方传 session 级稳定键，
    # agent 级归属由 get_workspace 的 (user_id, agent_id) 决定。
    _manager = SharedPvcK8sWorkspaceManager(
        shared_pvc_access_mode=config.shared_pvc_access_mode,
        max_active_pods=config.max_active_pods,
        pool_idle_ttl=config.pool_idle_ttl,
        redis_host=config.redis_host,
        redis_port=config.redis_port,
        redis_password=config.redis_password,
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
    _manager_config = marker
    logger.info(
        "[WorkspaceK8s] SharedPvc manager initialized namespace=%s "
        "image=%s pool=%d access_mode=%s",
        config.namespace,
        config.image,
        config.max_active_pods,
        config.shared_pvc_access_mode,
    )
    return _manager


def derived_workspace_id(*, session_id: str) -> str:
    """会话级缓存键。

    SharedPvc manager 强制 PER_SESSION，缓存键必须会话级；箱（PVC + 池 Pod）
    的归属由 ``get_workspace(user_id, agent_id, ...)`` 的 agent 参数决定，
    与缓存键正交。若这里用 user/agent 档，多会话会命中同一 workspace 对象、
    共用初始化时的 workdir，导致会话串工作目录。
    """
    from bocomagent.workspace_runtime.context import WorkspaceContext
    from bocomagent.workspace_runtime.isolation import derive_workspace_id

    return derive_workspace_id(
        WorkspaceContext(
            user_id="", session_id=session_id or "", agent_code=""
        ),
        "session",
    )


def _prewarm_docker_enabled() -> bool:
    """本地 Docker 池预热显式开关：默认关闭，避免按全量目标/用户铺容器。"""
    raw = (os.getenv("ADP_LOCAL_DOCKER_PREWARM_ENABLED") or "").strip()
    return raw.lower() in ("1", "true", "yes", "on")


def _prewarm_docker_users() -> list[str]:
    """预热用户清单（逗号分隔）：池按 user::owner 隔离，无用户则无可预热目标。"""
    raw = (os.getenv("ADP_LOCAL_DOCKER_PREWARM_USERS") or "").strip()
    return [item.strip() for item in raw.split(",") if item.strip()]


async def prewarm_local_docker_pools() -> dict[str, int]:
    """本地 Docker 池启动预热：活跃智能体/编排 × 本地用户预建容器及网关。"""
    if _configured_workspace_backend() != LOCAL_DOCKER_BACKEND:
        return {"containers": 0, "gateways": 0}
    manager = _manager_for_config(LOCAL_DOCKER_BACKEND)
    if not _prewarm_docker_enabled():
        logger.info(
            "[WorkspaceLocalDocker] prewarm skipped: "
            "ADP_LOCAL_DOCKER_PREWARM_ENABLED is not set"
        )
        return {"containers": 0, "gateways": 0}
    try:
        from bocomagent.config_runtime.registries import (
            get_current_snapshot,
        )
        from bocomagent.workspace_runtime.channel import (
            should_use_workspace,
        )

        snapshot = get_current_snapshot()
    except Exception as exc:  # noqa: BLE001 - 快照未就绪时跳过预热
        logger.warning(
            "[WorkspaceLocalDocker] prewarm skipped: snapshot unavailable: %s",
            exc,
        )
        return {"containers": 0, "gateways": 0}

    owners: list[str] = []
    for code, spec in sorted((snapshot.agents or {}).items()):
        try:
            if should_use_workspace(spec):
                owners.append(owner_key(TARGET_AGENT, code))
        except Exception:  # noqa: BLE001
            logger.debug(
                "[WorkspaceLocalDocker] workspace check failed agent=%s",
                code,
                exc_info=True,
            )
    orchestration_patterns = {
        "ROUTING",
        "PIPELINE_SEQUENTIAL",
        "PIPELINE_PARALLEL",
        "PIPELINE_LOOP",
        "MSGHUB",
        "DEBATE",
        "TODO_LIST",
    }
    for intent in (snapshot.intents or {}).values():
        pattern = str(getattr(intent, "pattern_type", "") or "").upper()
        intent_type = str(getattr(intent, "intent_type", "") or "").strip()
        if pattern in orchestration_patterns and intent_type:
            owners.append(owner_key(TARGET_ORCHESTRATION, intent_type))
    users = _prewarm_docker_users()
    if not owners or not users:
        logger.info(
            "[WorkspaceLocalDocker] prewarm skipped: owners=%d users=%d "
            "(set ADP_LOCAL_DOCKER_PREWARM_USERS to prewarm per-user pools)",
            len(owners),
            len(users),
        )
        return {"containers": 0, "gateways": 0}

    prewarm_fn = getattr(manager, "prewarm", None)
    if prewarm_fn is None:
        return {"containers": 0, "gateways": 0}
    logger.info(
        "[WorkspaceLocalDocker] starting prewarm owners=%d users=%d",
        len(owners),
        len(users),
    )
    return await prewarm_fn(owners=owners, users=users)


async def get_k8s_workspace(
    *,
    user_id: str,
    agent_code: str,
    session_id: str,
    family_code: str = "",
    backend: str | None = None,
) -> Any:
    """获取（必要时创建）会话对应的 K8s 沙箱并完成初始化。

    ``agent_code`` 用家族根 code（编排场景由 ``family_code`` 提供），使
    "用户 + 智能体家族" 落到同一块 PVC / 同一池 Pod；会话靠
    ``/workspace/sessions/{sid}/`` 子目录隔离。请求级编排目标优先：当前
    请求由编排发起时，所属池/PVC 归属编排目标键，所有子智能体共享同一个
    workspace 与容器，编排的池大小配置独立生效。
    """
    manager = _manager_for_config(backend)
    workspace_id = derived_workspace_id(session_id=session_id)
    orchestration = current_orchestration_target()
    if not orchestration and session_id:
        bound = await session_targets.resolve_session_target(session_id)
        if bound is not None and bound[0] == TARGET_ORCHESTRATION:
            orchestration = bound[1]
    owner_agent = workspace_owner_key(
        agent_code, family_code, orchestration
    )
    # 会话创建时判定的池归属优先：调试会话落到用户级固定调试池，
    # 编排请求由上面的 orchestration 分支保证仍归编排键，不受此覆盖影响。
    if not orchestration and session_id:
        bound_pool_owner = await session_targets.resolve_pool_owner(session_id)
        if bound_pool_owner:
            owner_agent = bound_pool_owner

    # 槽位复用模式（默认关闭）：会话边界的 stage-in/out 与槽位粘滞由通用
    # 接入层承接；关闭时直接走下面原有 manager 路径，行为完全不变。
    from ..session_slot.session_slot_workspace import get_session_slot_workspace

    slot_runtime = get_session_slot_workspace(manager)
    if slot_runtime is not None:
        # 容器配额闸门：owner 即配置归属键，quota 读该场景容器配额；
        # session_limit 为同一用户在同一容器内的会话数上限，满后分配新容器。
        from ..concurrency import concurrency_config

        quota = await concurrency_config.scene_containers(owner_agent)
        session_limit = await concurrency_config.session_limit_per_container()
        return await slot_runtime.get_workspace(
            user_id=user_id or "anonymous",
            agent=owner_agent,
            session_id=session_id or "",
            workspace_id=workspace_id,
            owner=owner_agent,
            quota=quota,
            session_limit=session_limit,
        )
    return await manager.get_workspace(
        user_id or "anonymous",
        owner_agent,
        session_id or "",
        workspace_id,
    )


def get_k8s_manager() -> Any | None:
    """返回已初始化的 manager 单例；未初始化返回 None，不触发创建。

    供并发配置端口做池大小缓存失效、删除智能体时回收池资源，
    不产生 K8s 连接副作用。
    """
    return _manager


async def cleanup_agent_pool(agent_code: str) -> None:
    """删除智能体时回收其 K8s 温池资源（池 Pod + 共享 PVC）。

    只使用本进程已初始化的 manager：未启用 K8s 或尚未装配过 workspace 时为
    no-op，不触发建连或 sweeper 副作用。manager.cleanup_pool 按
    ``agentscope.agent_id`` 标签精确匹配，失败只记录日志，不阻断删除主流程。
    跨进程的遗留池 Pod 由各实例 sweeper 的空闲回收兜底。
    """
    if not agent_code:
        return
    await _cleanup_pool_owner(owner_key(TARGET_AGENT, agent_code))


async def cleanup_orchestration_pool(intent_type: str) -> None:
    """删除编排时回收其独立温池资源（池 Pod + 共享 PVC）。"""
    if not intent_type:
        return
    await _cleanup_pool_owner(
        owner_key(TARGET_ORCHESTRATION, intent_type)
    )


async def _cleanup_pool_owner(owner: str) -> None:
    manager = _manager
    cleanup = getattr(manager, "cleanup_pool", None)
    if cleanup is None:
        return
    try:
        await cleanup(owner)
    except Exception:  # noqa: BLE001 - 资源回收失败不影响删除主流程
        logger.warning(
            "cleanup_pool failed (owner=%s)", owner, exc_info=True
        )


def get_session_workspace(session_id: str) -> Any | None:
    """取当前会话已装配的 K8s workspace（供 run 期活跃标记查询）。

    只查已初始化 manager 的会话缓存，不触发创建/路由。未启用 K8s、
    manager 未初始化或会话未装配时返回 None，调用方降级为 no-op。
    """
    manager = _manager
    if manager is None:
        return None
    workspace_id = derived_workspace_id(session_id=session_id)
    finder = getattr(manager, "find_workspace_by_id", None)
    if finder is None:
        return None
    return finder(workspace_id)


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

    if not _ADAPTER_BACKENDS.issubset(workspace_spec._VALID_BACKENDS):
        workspace_spec._VALID_BACKENDS = frozenset(
            set(workspace_spec._VALID_BACKENDS) | set(_ADAPTER_BACKENDS)
        )

    if getattr(workspace_toolkit.build_workspace_toolkit, "_bocomadp_k8s", False):
        return

    original_build = workspace_toolkit.build_workspace_toolkit
    original_acquire = workspace_toolkit.acquire_as_workspace

    async def acquire_with_k8s(ctx: Any, ws_spec: Any) -> Any:
        options = ws_spec.options if isinstance(ws_spec.options, dict) else {}
        marker = options.get("_adp_workspace_backend")
        if ws_spec.backend == "local" and marker in _ADAPTER_BACKENDS:
            effective = _effective_workspace_backend(str(marker))
            ws = await get_k8s_workspace(
                user_id=str(getattr(ctx, "user_id", "") or ""),
                agent_code=str(getattr(ctx, "agent_code", "") or ""),
                session_id=str(getattr(ctx, "session_id", "") or ""),
                family_code=str(getattr(ctx, "family_agent_code", "") or ""),
                backend=effective,
            )
            return WorkspaceHandle(
                backend=effective,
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
        file_ids: list[str] | None = None,
    ) -> WorkspaceToolkitResult:
        if ws_spec.backend in _ADAPTER_BACKENDS:
            local_spec = WorkspaceSpec(
                enabled=True,
                backend="local",
                isolation=ws_spec.isolation,
                options={
                    **dict(ws_spec.options or {}),
                    "_adp_workspace_backend": ws_spec.backend,
                },
            )
            return await original_build(
                skill_codes,
                agent_code,
                ctx,
                local_spec,
                file_ids=file_ids,
            )
        return await original_build(
            skill_codes, agent_code, ctx, ws_spec, file_ids=file_ids
        )

    setattr(build_with_k8s, "_bocomadp_k8s", True)
    workspace_toolkit.acquire_as_workspace = acquire_with_k8s
    workspace_toolkit.build_workspace_toolkit = build_with_k8s

    try:
        from .k8s_exec_patch import apply_k8s_exec_patch

        apply_k8s_exec_patch()
    except Exception as exc:  # noqa: BLE001 - 补丁失败降级为告警
        logger.warning("[WorkspaceK8s] apply k8s exec patch failed: %s", exc)

    _install_slot_release_middleware()
    logger.info("[WorkspaceK8s] SDK workspace runtime patched for backend=k8s")


def _install_slot_release_middleware() -> None:
    """给每个 Agent 追加 per-session 的 run 活跃标记中间件。

    走 SDK 现成的中间件装配链（``chat_agent_builder`` 调用的
    ``build_agent_middlewares``），在返回结果后追加一个实例；不注册
    yml 别名、不依赖 ``MIDDLEWARE_ENABLED``、不改 whl。中间件在 run
    期经 :func:`get_session_workspace` 取 workspace，非 K8s 后端或
    未装配时自动 no-op。幂等。
    """
    if _configured_workspace_backend() not in _ADAPTER_BACKENDS:
        return
    try:
        from bocomagent.executor.tools import middleware_registry
    except ImportError as exc:  # pragma: no cover
        logger.warning("[WorkspaceK8s] middleware registry unavailable: %s", exc)
        return

    if getattr(
        middleware_registry.build_agent_middlewares,
        "_bocomadp_slot_release",
        False,
    ):
        return

    original = middleware_registry.build_agent_middlewares

    def build_with_slot_release(ctx: Any) -> list[Any]:
        items = list(original(ctx) or [])
        session_id = str(getattr(ctx, "session_id", "") or "")
        if session_id:
            from .slot_release import SlotReleaseMiddleware

            items.append(SlotReleaseMiddleware(session_id=session_id))
        return items

    setattr(build_with_slot_release, "_bocomadp_slot_release", True)
    middleware_registry.build_agent_middlewares = build_with_slot_release
    logger.info("[WorkspaceK8s] slot-release middleware installed")
