"""本地 Docker 池化 Workspace 后端（仅本地联调，生产使用 K8s SharedPvc）。

语义对齐 ``SharedPvcK8sWorkspaceManager``，用于在没有可用 K8s 集群/镜像
导入的本地环境验证池化隔离、池大小热更新与清理：

- 每 ``(user, owner)`` 一个 Docker named volume 挂到容器 ``/workspace``；
  会话工作目录 ``/workspace/sessions/{sid}``，技能/MCP 共享区
  ``/workspace/shared/``；owner 为智能体或编排目标键（见
  :mod:`.concurrency_target`）。
- 池大小读同一 Redis 键 ``agentscope:pool:{owner}.max_active_pods``；
  ``0`` 表示不池化、按会话创建独立容器。
- 池容器名 ``as-ws-{pool_hash}-{i}``，路由 ``hash(session_id) % N``；
  槽位模式一槽一容器，pool_hash 为可读 ``slot-{i}``，容器名即
  ``as-ws-slot-{i}``（不追加 -0）；
  复用 SDK ``DockerBackend`` 执行命令/读写文件，``GatewayClient`` 通过
  backend.exec_shell 在容器内调用网关，无需端口映射。
- 活跃标记/心跳由 ``SlotReleaseMiddleware`` 驱动刷新最后使用时间，
  sweeper 按 ``pool_idle_ttl`` 回收空闲池容器；删除智能体/编排调用
  ``cleanup_pool(owner)`` 清理容器与卷。

安全边界：通过挂载 ``/var/run/docker.sock`` 直连本地 Docker daemon，
等价宿主 root，仅限本地开发单实例；``PlatformSettings.validate`` 在
``ENV=prd`` 时拒绝 ``WORKSPACE_BACKEND=local_docker``。
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import posixpath
import re
import shlex
import time
from dataclasses import dataclass
from typing import Any

from agentscope.workspace._docker._docker_backend import DockerBackend
from agentscope.workspace._gateway_client import GatewayClient
from agentscope.workspace._sandboxed_base import SandboxedWorkspaceBase

from .workspace_pool import (
    POOL_AGENT_LABEL,
    POOL_LABEL,
    POOL_OWNER_HASH_LABEL,
    POOL_SCOPE_LABEL,
    PoolSizeResolver,
    gateway_start_lock,
    owner_hash_label,
    physical_owner_key,
)

logger = logging.getLogger("bocomadp.adapters.local_docker")

CONTAINER_ROOT = "/workspace"
GATEWAY_HOME = "/root/.agentscope"
GATEWAY_PORT = 5600
DEFAULT_SCOPE = "bocomadp"

AGENT_ID_LABEL = "agentscope.agent_id"
VOLUME_LABEL = "agentscope.pool.volume"

_UNSAFE_LABEL_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _safe_label(value: str, max_len: int = 63) -> str:
    cleaned = _UNSAFE_LABEL_RE.sub("-", value or "")
    cleaned = cleaned.strip("-._")
    return (cleaned or "x")[:max_len].rstrip("-._")


def _env(name: str, default: str = "") -> str:
    return (os.getenv(f"ADP_LOCAL_DOCKER_{name}") or default).strip()


@dataclass(frozen=True)
class LocalDockerConfig:
    image: str
    gateway_port: int = GATEWAY_PORT
    max_active_pods: int = 1
    pool_idle_ttl: float = 7200.0
    sweep_interval: float = 300.0
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_password: str = ""
    scope: str = DEFAULT_SCOPE

    @classmethod
    def from_env(cls) -> "LocalDockerConfig":
        return cls(
            image=_env("IMAGE"),
            gateway_port=int(_env("GATEWAY_PORT", str(GATEWAY_PORT))),
            max_active_pods=int(_env("MAX_ACTIVE_PODS", "1") or "1"),
            pool_idle_ttl=float(_env("POOL_IDLE_TTL", "7200")),
            sweep_interval=float(_env("SWEEP_INTERVAL", "300")),
            redis_host=os.getenv("REDIS_HOST", "localhost").strip(),
            redis_port=int(os.getenv("REDIS_PORT", "6379")),
            redis_password=os.getenv("REDIS_PASSWORD", "") or "",
            scope=_env("SCOPE", DEFAULT_SCOPE) or DEFAULT_SCOPE,
        )

    def validate(self) -> None:
        if not self.image:
            raise ValueError(
                "WORKSPACE_BACKEND=local_docker 需要配置本地工作区镜像名"
            )
        if not self.scope:
            raise ValueError(
                "WORKSPACE_BACKEND=local_docker 需要配置实例作用域 scope"
            )


class LocalDockerPoolWorkspace(SandboxedWorkspaceBase):
    """池化容器工作区：容器由 Manager 管理，close 不删池容器。"""

    _gateway_home = GATEWAY_HOME
    _bootstrap_cmd_timeout = 120.0
    gateway_port: int = GATEWAY_PORT

    def __init__(
        self,
        *,
        workspace_id: str,
        session_id: str,
        owner: str,
        pool_hash: str,
        container_name: str,
        manager: "LocalDockerPoolManager",
        on_demand: bool = False,
        gateway_port: int = GATEWAY_PORT,
        refresh_heartbeat_interval: float = 0.0,
        default_mcps: list[Any] | None = None,
        skill_paths: list[str] | None = None,
    ) -> None:
        super().__init__(
            workspace_id=workspace_id,
            default_mcps=default_mcps,
            skill_paths=skill_paths,
        )
        self._session_id = session_id
        self._owner = owner
        self._pool_hash = pool_hash
        self._container_name = container_name
        self._manager = manager
        self._on_demand = on_demand
        self._container: Any = None
        self.gateway_port = gateway_port
        self.refresh_heartbeat_interval = (
            refresh_heartbeat_interval if not on_demand else 0.0
        )
        self._run_active = False
        self.workdir = posixpath.join(
            CONTAINER_ROOT,
            "sessions",
            _safe_label(session_id or workspace_id),
        )
        self.instructions = (
            "<workspace>你可以访问一个位于{workdir}的{backend}工作区，"
            "其目录结构如下："
            "\n\n```"
            "\n/workspace/"
            "\n├── shared/            # 所有会话共享"
            "\n│   ├── skills/        # 可复用的技能目录"
            "\n│   └── .mcp           # MCP 配置"
            "\n└── sessions/"
            "\n    └── <session>/    # 你的工作目录"
            "\n        ├── data/      # 卸载的多模态文件——系统管理"
            "\n        ├── sessions/  # 卸载的会话上下文与工具结果——系统管理"
            "\n        └── user-data/ # 用户工作目录"
            "\n```"
            "\n\n你的工作目录是{workdir}。"
        ).format(backend="Docker-based", workdir=self.workdir)

    @property
    def _skills_dir(self) -> str:
        """共享区技能目录（所有会话共享）。"""
        return self.get_backend().join_path(
            CONTAINER_ROOT, "shared", "skills"
        )

    @property
    def _mcp_file(self) -> str:
        """共享区 MCP 配置文件。"""
        return self.get_backend().join_path(
            CONTAINER_ROOT, "shared", ".mcp"
        )

    async def _provision_backend(self) -> None:
        container = await self._manager.get_container(
            self._container_name
        )
        if container is None:
            raise RuntimeError(
                f"本地 Docker 池容器不可用：{self._container_name}"
            )
        self._container = container
        self._backend = DockerBackend(container, CONTAINER_ROOT)

    async def _teardown_backend(self) -> None:
        # 池容器由 Manager 生命周期管理，session close 只拆连接；
        # 按需模式（pool_size=0）的独立容器随 workspace 关闭删除。
        if self._on_demand and self._container_name:
            with contextlib.suppress(Exception):
                await self._manager.delete_container(
                    self._container_name
                )
        self._container = None
        self._backend = None

    async def _gateway_healthy(self) -> bool:
        try:
            backend = self.get_backend()
        except RuntimeError:
            return False
        probe = GatewayClient(
            backend=backend,
            gateway_port=self.gateway_port,
            timeout=30.0,
            gateway_log_path=self._gateway_log,
        )
        try:
            return await probe.health()
        except Exception:  # noqa: BLE001
            return False

    async def _setup_mcp_gateway(self) -> None:
        async with gateway_start_lock(f"docker:{self._container_name}"):
            await self._setup_mcp_gateway_locked()

    async def _setup_mcp_gateway_locked(self) -> None:
        if await self._gateway_healthy():
            self._gateway = GatewayClient(
                backend=self.get_backend(),
                gateway_port=self.gateway_port,
                timeout=30.0,
                gateway_log_path=self._gateway_log,
            )
            return
        await super()._setup_mcp_gateway()

    def set_run_active(self, active: bool) -> None:
        self._run_active = active

    async def refresh_active(self) -> None:
        if self._manager is not None and self._pool_hash:
            self._manager.touch_pool(self._pool_hash)


class LocalDockerPoolManager:
    """本地 Docker 池管理器（对齐 SharedPvc manager 对外接口）。"""

    def __init__(
        self,
        *,
        image: str,
        gateway_port: int = GATEWAY_PORT,
        max_active_pods: int = 1,
        pool_idle_ttl: float = 7200.0,
        sweep_interval: float = 300.0,
        redis_host: str = "localhost",
        redis_port: int = 6379,
        redis_password: str = "",
        scope: str = DEFAULT_SCOPE,
        docker_client: Any = None,
    ) -> None:
        self._image = image
        self._gateway_port = gateway_port
        self._pool_idle_ttl = pool_idle_ttl
        self._sweep_interval = sweep_interval
        self._scope = scope or DEFAULT_SCOPE
        self._scope_label = _safe_label(self._scope)
        from ..concurrency.concurrency_config import debug_containers

        self._pool_sizes = PoolSizeResolver(
            max_active_pods,
            redis_host=redis_host,
            redis_port=redis_port,
            redis_password=redis_password,
            cache_ttl=self.POOL_SIZE_CACHE_TTL,
            debug_default=debug_containers(),
        )
        self._docker_client = docker_client
        self._owns_docker_client = docker_client is None
        self._client_lock = asyncio.Lock()
        self._cache: dict[str, tuple[Any, float]] = {}
        self._cache_signatures: dict[str, tuple[str, int]] = {}
        self._lock = asyncio.Lock()
        self._pool_last_used: dict[str, float] = {}
        self._sweep_task: asyncio.Task | None = None

    # ── docker/redis access ──────────────────────────────────────

    async def _docker(self) -> Any:
        if self._docker_client is not None:
            return self._docker_client
        async with self._client_lock:
            if self._docker_client is None:
                import aiodocker

                self._docker_client = aiodocker.Docker()
                self._owns_docker_client = True
        return self._docker_client

    # ── pool size (same hot-layer contract as K8s manager) ───────

    POOL_SIZE_CACHE_TTL = 5.0

    async def _get_pool_size(self, agent_id: str) -> int:
        return await self._pool_sizes.get(agent_id)

    def invalidate_pool_size(self, agent_id: str) -> None:
        self._pool_sizes.invalidate(agent_id)

    def invalidate_all_pool_sizes(self) -> None:
        self._pool_sizes.invalidate_all()

    # ── naming ───────────────────────────────────────────────────

    @staticmethod
    def _pool_hash(physical_owner: str) -> str:
        """物理池键（``user::owner``）→ 容器池/卷名，按用户+目标隔离。

        传入的是物理归属键（含用户维度），不是并发配置键。配置键（裸
        ``agent_code`` / ``orchestration:*`` / ``debug:{user}``）仍用于
        pool size 热层读取与容器清理标签，见 :meth:`get_workspace`。

        槽位键（``session-slot:{i}``）直接用可读的 ``slot-{i}``：槽位号即
        稳定物理标识，无需哈希；业务池/调试池的任意 owner 仍哈希以生成
        合法名字。
        """
        from ..session_slot.naming import pool_name_of

        hashed = hashlib.blake2b(
            str(physical_owner).encode("utf-8"), digest_size=12
        ).hexdigest()
        return pool_name_of(str(physical_owner), hashed=hashed)

    @staticmethod
    def _container_name(pool_hash: str, index: int) -> str:
        # 槽位模式一槽一容器，pool_hash 已是可读的 slot-{i}，index 恒为 0，
        # 追加 -0 只是冗余；业务池仍按 pool_hash-index 区分池内多个容器。
        if pool_hash.startswith("slot-") and pool_hash[5:].isdigit():
            return f"as-ws-{pool_hash}"
        return f"as-ws-{pool_hash}-{index}"

    @staticmethod
    def _volume_name(pool_hash: str) -> str:
        return f"as-ws-vol-{pool_hash}"

    # ── container lifecycle ──────────────────────────────────────

    @staticmethod
    async def _show(container: Any) -> dict[str, Any]:
        attrs = getattr(container, "_attributes", None)
        if attrs:
            return attrs
        try:
            return await container.show()
        except Exception:  # noqa: BLE001
            return {}

    async def _container_running(
        self, name: str, *, start_if_stopped: bool = False
    ) -> Any | None:
        try:
            client = await self._docker()
            container = await client.containers.get(name)
        except Exception:  # noqa: BLE001 - 404/daemon unavailable
            return None
        attrs = await self._show(container)
        state = attrs.get("State") or {}
        if state.get("Running"):
            return container
        if not start_if_stopped:
            return None
        try:
            await container.start()
        except Exception:  # noqa: BLE001
            return None
        attrs = await self._show(container)
        return container if (attrs.get("State") or {}).get("Running") else None

    async def get_container(self, name: str) -> Any | None:
        return await self._container_running(name, start_if_stopped=True)

    async def _create_container(
        self,
        *,
        name: str,
        owner: str,
        pool_hash: str,
        mount_source: str | None = None,
    ) -> Any:
        """创建池容器。

        ``mount_source`` 给定则把宿主目录绑定挂载到 ``/workspace``（槽位复用
        模式：工作区是槽位目录，跨用户复用时只清空会话子树）；否则沿用命名卷
        ``as-ws-vol-{pool_hash}``（现有用户级隔离路径，行为不变）。
        """
        client = await self._docker()
        volume = self._volume_name(pool_hash)
        source = mount_source or volume
        config = {
            "Image": self._image,
            "Cmd": ["sleep", "infinity"],
            "WorkingDir": CONTAINER_ROOT,
            "Labels": {
                POOL_LABEL: "local",
                POOL_AGENT_LABEL: pool_hash,
                POOL_SCOPE_LABEL: self._scope_label,
                POOL_OWNER_HASH_LABEL: owner_hash_label(owner),
                AGENT_ID_LABEL: _safe_label(owner),
                VOLUME_LABEL: "" if mount_source else volume,
            },
            "HostConfig": {
                "Binds": [f"{source}:{CONTAINER_ROOT}"],
            },
        }
        try:
            container = await client.containers.create(
                config, name=name
            )
        except Exception:  # noqa: BLE001 - 并发创建同名：复用已有
            existing = await self._container_running(
                name, start_if_stopped=True
            )
            if existing is not None:
                return existing
            raise
        await container.start()
        return container

    async def _ensure_pool(
        self,
        *,
        owner: str,
        pool_hash: str,
        pool_size: int,
        mount_source: str | None = None,
    ) -> list[str]:
        names: list[str] = []
        for index in range(pool_size):
            name = self._container_name(pool_hash, index)
            container = await self._container_running(
                name, start_if_stopped=True
            )
            if container is None:
                await self._create_container(
                    name=name,
                    owner=owner,
                    pool_hash=pool_hash,
                    mount_source=mount_source,
                )
            names.append(name)
        return names

    async def delete_container(self, name: str) -> None:
        try:
            client = await self._docker()
            container = await client.containers.get(name)
            await container.delete(force=True)
        except Exception:  # noqa: BLE001
            logger.debug(
                "local_docker: delete container failed (name=%s)",
                name,
                exc_info=True,
            )

    # ── workspace lifecycle ──────────────────────────────────────

    def _new_workspace(self, **kwargs: Any) -> Any:
        return LocalDockerPoolWorkspace(**kwargs)

    async def _workspace_alive(self, ws: Any) -> bool:
        name = getattr(ws, "_container_name", "")
        if not name:
            return False
        container = await self._container_running(name)
        return container is not None

    async def get_workspace(
        self,
        user_id: str,
        agent_id: str,
        session_id: str,
        workspace_id: str | None = None,
        *,
        physical_owner: str | None = None,
        workspace_root: str | None = None,
        physical_generation: int | None = None,
    ) -> Any:
        """获取本地 Docker 工作区；槽位模式按 (owner, 世代) 校验缓存签名。"""
        # 配置键保持裸 owner（agent_code / orchestration:* / debug:{user}），
        # 供并发热层读取与清理标签使用；物理池/卷按 user::owner 拆开隔离。
        # 槽位复用模式由通用接入层传入 slot 维度的 physical_owner 与
        # workspace_root（宿主目录绑定挂载），覆盖上面的用户级默认物理键；
        # 二者必须成对出现，避免"槽位键 + 用户卷"这类错配。
        owner = (agent_id or "agent").strip() or "agent"
        session = session_id or workspace_id or ""
        workspace_id = workspace_id or hashlib.blake2b(
            f"session:{session}".encode("utf-8"), digest_size=16
        ).hexdigest()
        if (physical_owner is None) != (workspace_root is None):
            raise ValueError(
                "physical_owner 与 workspace_root 必须同时给定或同时省略"
            )
        owner_key = physical_owner or physical_owner_key(user_id, owner)
        pool_hash = self._pool_hash(owner_key)
        cache_signature = (owner_key, int(physical_generation or 0))

        cached = await self._cache_get(workspace_id)
        if cached is not None:
            if (
                self._cache_signatures.get(workspace_id) == cache_signature
                and await self._workspace_alive(cached)
            ):
                self.touch_pool(pool_hash)
                async with self._lock:
                    self._cache[workspace_id] = (cached, time.monotonic())
                return cached
            await self._evict_cached(workspace_id)

        pool_size = await self._get_pool_size(owner)
        on_demand = pool_size <= 0
        if workspace_root is not None:
            # 槽位复用模式：一个槽位一个固定容器，绑定该槽位的宿主目录。
            # 容器名即 pool_hash-0；跨用户切换只清空会话子树，容器与挂载源
            # 复用，不做按用户拆卷，也不走按需独立容器。
            on_demand = False
            pool_size = 1
            names = await self._ensure_pool(
                owner=owner,
                pool_hash=pool_hash,
                pool_size=1,
                mount_source=workspace_root,
            )
            chosen = names[0]
        elif on_demand:
            # 按需模式用独立容器，不能复用共享池容器
            digest = hashlib.blake2b(
                workspace_id.encode("utf-8"), digest_size=8
            ).hexdigest()
            name = f"as-ws-{pool_hash}-on-{digest}"
            container = await self._container_running(
                name, start_if_stopped=True
            )
            if container is None:
                await self._create_container(
                    name=name, owner=owner, pool_hash=pool_hash
                )
            chosen = name
        else:
            names = await self._ensure_pool(
                owner=owner, pool_hash=pool_hash, pool_size=pool_size
            )
            start = (
                int.from_bytes(
                    hashlib.sha256(session.encode("utf-8")).digest()[:4],
                    "big",
                )
                % pool_size
            )
            chosen = ""
            for offset in range(pool_size):
                candidate = names[(start + offset) % pool_size]
                if await self._container_running(candidate):
                    chosen = candidate
                    break
            if not chosen:
                raise RuntimeError(
                    f"本地 Docker 池无可用容器 (owner={owner})"
                )

        ws = self._new_workspace(
            workspace_id=workspace_id,
            session_id=session,
            owner=owner,
            pool_hash=pool_hash,
            container_name=chosen,
            manager=self,
            on_demand=on_demand,
            gateway_port=self._gateway_port,
            refresh_heartbeat_interval=max(self._pool_idle_ttl / 2.0, 30.0),
        )
        await ws.initialize()
        async with self._lock:
            self._cache[workspace_id] = (ws, time.monotonic())
            self._cache_signatures[workspace_id] = cache_signature
        self.touch_pool(pool_hash)
        self._ensure_sweeper()
        return ws

    async def _cache_get(self, workspace_id: str) -> Any | None:
        async with self._lock:
            entry = self._cache.get(workspace_id)
            return entry[0] if entry is not None else None

    async def _evict_cached(self, workspace_id: str) -> None:
        async with self._lock:
            entry = self._cache.pop(workspace_id, None)
            self._cache_signatures.pop(workspace_id, None)
        ws = entry[0] if entry else None
        if ws is not None:
            await self._safe_close(ws)

    async def evict_workspace(self, workspace_id: str) -> None:
        """驱逐并关闭指定工作区的进程内缓存（跨副本世代/槽位切换时使用）。"""
        await self._evict_cached(workspace_id)

    @staticmethod
    async def _safe_close(ws: Any) -> None:
        with contextlib.suppress(Exception):
            await ws.close()

    def find_workspace_by_id(self, workspace_id: str) -> Any | None:
        entry = self._cache.get(workspace_id)
        return entry[0] if entry is not None else None

    def touch_pool(self, pool_hash: str) -> None:
        if pool_hash:
            self._pool_last_used[pool_hash] = time.monotonic()

    # ── cleanup & sweeper ────────────────────────────────────────

    async def _listed_containers(self, *labels: str) -> list[tuple[Any, dict]]:
        try:
            client = await self._docker()
            # aiodocker 会把 filters 原样作为 query 参数传给 Docker API，
            # Docker 要求它是 JSON 字符串而不是 dict。
            items = await client.containers.list(
                all=True,
                filters=json.dumps({"label": list(labels)}),
            )
        except Exception:  # noqa: BLE001
            logger.warning(
                "local_docker: list containers failed (labels=%s)",
                labels,
                exc_info=True,
            )
            return []
        result: list[tuple[Any, dict]] = []
        for item in items or []:
            result.append((item, await self._show(item)))
        return result

    async def _delete_volume(self, client: Any, name: str) -> None:
        if not name:
            return
        try:
            remove = getattr(
                getattr(client, "volumes", None), "remove", None
            )
            if remove is not None:
                await remove(name)
            else:
                await client._query_json(  # type: ignore[attr-defined]
                    f"volumes/{name}", method="DELETE"
                )
        except Exception:  # noqa: BLE001 - 卷仍被占用或不存在
            logger.debug(
                "local_docker: delete volume failed (name=%s)", name
            )

    async def preheat_gateway(self, container_name: str) -> bool:
        """在池容器内启动常驻网关并等待健康（启动预热用）。"""
        async with gateway_start_lock(f"docker:{container_name}"):
            container = await self.get_container(container_name)
            if container is None:
                return False
            backend = DockerBackend(container, CONTAINER_ROOT)
            gateway_log = posixpath.join(GATEWAY_HOME, "gateway.log")
            probe = GatewayClient(
                backend=backend,
                gateway_port=self._gateway_port,
                timeout=30.0,
                gateway_log_path=gateway_log,
            )
            try:
                if await probe.health():
                    return True
            except Exception:  # noqa: BLE001
                pass
            await backend.exec_shell(
                ["mkdir", "-p", "/workspace/shared", "/workspace/sessions"],
                timeout=30.0,
            )
            await backend.exec_shell(
                ["sh", "-c", "pkill -f '[_]mcp_gateway_app.py' || true"],
                timeout=30.0,
            )
            gateway_python = posixpath.join(
                GATEWAY_HOME, ".venv", "bin", "python"
            )
            gateway_script = posixpath.join(
                GATEWAY_HOME, "_mcp_gateway_app.py"
            )
            launch_cmd = (
                f"nohup {shlex.quote(gateway_python)} -u "
                f"{shlex.quote(gateway_script)} "
                f"--port {self._gateway_port} "
                f"> {shlex.quote(gateway_log)} 2>&1 &"
            )
            await backend.exec_shell(
                ["sh", "-c", launch_cmd], timeout=30.0
            )
            deadline = time.monotonic() + 20.0
            delay = 0.1
            while time.monotonic() < deadline:
                try:
                    if await probe.health():
                        return True
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(delay)
                delay = min(delay * 1.5, 1.0)
            logger.warning(
                "local_docker: warm gateway timeout (container=%s)",
                container_name,
            )
            return False

    async def prewarm(
        self,
        *,
        owners: list[str],
        users: list[str],
        concurrency: int = 4,
    ) -> dict[str, int]:
        """启动期按 user×owner 预热池容器并预启动网关。

        池按 ``user::owner`` 物理隔离，预热必须用与会话相同的物理键，
        否则建出的容器不会被任何会话命中，只会占用资源直到被 sweeper 回收。
        """
        owner_keys = [o for o in dict.fromkeys(owners) if o]
        user_keys = [u for u in dict.fromkeys(users) if u]
        if not owner_keys or not user_keys:
            return {"containers": 0, "gateways": 0}
        created: list[str] = []
        for owner in owner_keys:
            pool_size = await self._get_pool_size(owner)
            if pool_size <= 0:
                continue
            for user in user_keys:
                pool_hash = self._pool_hash(physical_owner_key(user, owner))
                names = await self._ensure_pool(
                    owner=owner, pool_hash=pool_hash, pool_size=pool_size
                )
                self.touch_pool(pool_hash)
                created.extend(names)
        if not created:
            return {"containers": 0, "gateways": 0}
        semaphore = asyncio.Semaphore(max(1, int(concurrency)))

        async def _warm(name: str) -> bool:
            async with semaphore:
                return await self.preheat_gateway(name)

        results = await asyncio.gather(
            *(_warm(name) for name in created), return_exceptions=True
        )
        healthy = sum(1 for item in results if item is True)
        for item in results:
            if isinstance(item, Exception):
                logger.warning(
                    "local_docker: warm gateway failed: %s", item
                )
        self._ensure_sweeper()
        logger.info(
            "local_docker: prewarmed %d container(s), %d gateway(s) "
            "for %d owner(s) × %d user(s)",
            len(created),
            healthy,
            len(owner_keys),
            len(user_keys),
        )
        return {"containers": len(created), "gateways": healthy}

    async def cleanup_pool(self, agent_id: str) -> None:
        """删除当前实例作用域内目标对应容器与卷；失败只记录日志。"""
        if not agent_id:
            return
        containers = await self._listed_containers(
            f"{POOL_SCOPE_LABEL}={self._scope_label}",
            f"{POOL_OWNER_HASH_LABEL}={owner_hash_label(agent_id)}",
        )
        if not containers:
            return
        client = await self._docker()
        deleted_names: set[str] = set()
        volumes: set[str] = set()
        for container, attrs in containers:
            name = str(attrs.get("Name", "")).lstrip("/")
            labels = (attrs.get("Config") or {}).get("Labels") or {}
            if labels.get(VOLUME_LABEL):
                volumes.add(str(labels[VOLUME_LABEL]))
            try:
                await container.delete(force=True)
            except Exception:  # noqa: BLE001
                logger.warning(
                    "local_docker: cleanup container failed (name=%s)",
                    name,
                    exc_info=True,
                )
                continue
            if name:
                deleted_names.add(name)
        for name in deleted_names:
            entries = [
                wid
                for wid, (ws, _ts) in self._cache.items()
                if getattr(ws, "_container_name", "") == name
            ]
            for wid in entries:
                await self._evict_cached(wid)
        for volume in volumes:
            await self._delete_volume(client, volume)

    async def close_all(self) -> None:
        if self._sweep_task is not None:
            self._sweep_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._sweep_task
            self._sweep_task = None
        async with self._lock:
            cached = [ws for ws, _ in self._cache.values()]
            self._cache.clear()
            self._cache_signatures.clear()
        for ws in cached:
            await self._safe_close(ws)
        try:
            containers = await self._listed_containers(
                f"{POOL_LABEL}=local",
                f"{POOL_SCOPE_LABEL}={self._scope_label}",
            )

            async def _delete(item: Any) -> None:
                with contextlib.suppress(Exception):
                    await item.delete(force=True)

            await asyncio.gather(
                *(_delete(item) for item, _attrs in containers)
            )
        except Exception:  # noqa: BLE001
            pass
        if (
            self._owns_docker_client
            and self._docker_client is not None
        ):
            with contextlib.suppress(Exception):
                await self._docker_client.close()
        self._docker_client = None
        await self._pool_sizes.close()

    def _ensure_sweeper(self) -> None:
        if self._sweep_task is not None and not self._sweep_task.done():
            return
        self._sweep_task = asyncio.create_task(self._sweep_loop())

    async def _sweep_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self._sweep_interval)
                try:
                    await self._sweep_once()
                except Exception:  # noqa: BLE001
                    logger.warning(
                        "local_docker: sweeper iteration failed",
                        exc_info=True,
                    )
        except asyncio.CancelledError:
            raise

    async def _sweep_once(self) -> None:
        now = time.monotonic()
        async with self._lock:
            items = list(self._cache.items())
        busy: set[str] = set()
        for wid, (ws, _ts) in items:
            if getattr(ws, "_run_active", False):
                pool_hash = getattr(ws, "_pool_hash", "")
                if pool_hash:
                    busy.add(pool_hash)
                    self.touch_pool(pool_hash)
                self._cache[wid] = (ws, now)

        containers = await self._listed_containers(
            f"{POOL_LABEL}=local",
            f"{POOL_SCOPE_LABEL}={self._scope_label}",
        )
        if not containers:
            return
        client = await self._docker()
        for container, attrs in containers:
            labels = (attrs.get("Config") or {}).get("Labels") or {}
            pool_hash = str(labels.get(POOL_AGENT_LABEL) or "")
            if not pool_hash or pool_hash in busy:
                continue
            last = self._pool_last_used.get(pool_hash)
            if last is None:
                self._pool_last_used[pool_hash] = now
                continue
            if now - last <= self._pool_idle_ttl:
                continue
            name = str(attrs.get("Name", "")).lstrip("/")
            volume = str(labels.get(VOLUME_LABEL) or "")
            try:
                await container.delete(force=True)
            except Exception:  # noqa: BLE001
                continue
            if name:
                entries = [
                    wid
                    for wid, (ws, _ts) in self._cache.items()
                    if getattr(ws, "_container_name", "") == name
                ]
                for wid in entries:
                    await self._evict_cached(wid)
            if volume:
                await self._delete_volume(client, volume)
            self._pool_last_used.pop(pool_hash, None)
            logger.info(
                "local_docker: swept idle pool container %r (owner_hash=%s)",
                name,
                pool_hash,
            )


__all__ = [
    "LocalDockerConfig",
    "LocalDockerPoolManager",
    "LocalDockerPoolWorkspace",
]
