"""会话粘滞槽位与无状态沙箱归还复用的通用接入层（不绑定后端）。

SDK 的读写始终发生在沙箱内，本模块不改 SDK whl。它只在会话生命周期边界
把会话文件在对象存储（权威源）与沙箱工作区（运行时缓存）之间搬运：

- 激活前 stage-in：从归档把会话工作区恢复到沙箱可见的目录；
- 归还时 stage-out：把会话工作区推回归档并清空沙箱侧会话子树。

槽位到具体容器/Pod 的映射通过 manager 的 ``physical_owner`` /
``workspace_root`` 参数注入——本模块只依赖 manager 暴露的 ``get_workspace``
接口，不感知 Docker / K8s / 其他后端。默认关闭（``ADP_SESSION_SLOT_ENABLED``），
关闭时现有"用户级隔离"路径完全不变。

为什么 stage-in 放在这里而非 SDK：``get_k8s_workspace`` 是 toolkit 构造
workspace 的同一入口，在其返回前完成恢复即可保证 SDK 工具第一次读写前数据
就位；同一会话后续再次获取 workspace（附件/产物接口）跳过恢复，避免覆盖
运行期尚未归档的新产物。
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import posixpath
import shutil
import uuid
from dataclasses import dataclass
from typing import Any

from .session_archive import (
    LocalDirArchiveStore,
    S3ArchiveStore,
    SessionArchiveStore,
    archive_key,
)
from .slot_ledger import build_slot_ledger
from .slot_pool import SlotPool

logger = logging.getLogger("bocomadp.adapters.session_slot_workspace")

_ENV_PREFIX = "ADP_SESSION_SLOT_"

# 预热用合成身份：physical_owner 覆盖后 user/agent 不参与池键，仅用于构造
# workspace_id；不会与任何真实会话（session_id 为用户侧值）冲突。
_PREWARM_IDENTITY = "__slot_prewarm__"


def _env(name: str, default: str = "") -> str:
    return (os.getenv(f"{_ENV_PREFIX}{name}") or default).strip()


def _env_bool(name: str, default: bool = False) -> bool:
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
class SessionSlotConfig:
    """槽位复用配置；环境变量前缀 ``ADP_SESSION_SLOT_``。"""

    enabled: bool = False
    slots: int = 8
    idle_ttl: float = 300.0
    tenant: str = "default"
    workdir_root: str = "/tmp/bocomadp-session-slots"
    sweep_interval: float = 60.0
    archive_backend: str = "local"
    archive_root: str = "/tmp/bocomadp-session-archive"
    s3_endpoint: str = ""
    s3_bucket: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_region: str = "us-east-1"
    ledger_backend: str = "redis"
    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    redis_password: str = ""
    redis_db: int = 0
    lock_ttl: float = 1800.0

    @classmethod
    def from_env(cls) -> "SessionSlotConfig":
        # 物理槽位数 = 全局容器上限，不再有独立 SLOTS 变量。
        from ....config import PlatformSettings

        slots = PlatformSettings.from_env().max_containers
        redis_port_raw = os.getenv("REDIS_PORT", "6379") or "6379"
        redis_db_raw = os.getenv("REDIS_DB", "0") or "0"
        return cls(
            enabled=_env_bool("ENABLED", False),
            slots=slots,
            idle_ttl=_env_float("IDLE_TTL", 300.0),
            tenant=_env("TENANT", "default") or "default",
            workdir_root=_env("WORKDIR_ROOT", "/tmp/bocomadp-session-slots")
            or "/tmp/bocomadp-session-slots",
            sweep_interval=_env_float("SWEEP_INTERVAL", 60.0),
            archive_backend=_env("ARCHIVE_BACKEND", "local") or "local",
            archive_root=_env(
                "ARCHIVE_ROOT", "/tmp/bocomadp-session-archive"
            )
            or "/tmp/bocomadp-session-archive",
            s3_endpoint=_env("S3_ENDPOINT"),
            s3_bucket=_env("S3_BUCKET"),
            s3_access_key=_env("S3_ACCESS_KEY"),
            s3_secret_key=_env("S3_SECRET_KEY"),
            s3_region=_env("S3_REGION", "us-east-1") or "us-east-1",
            ledger_backend=(_env("LEDGER", "redis") or "redis").lower(),
            redis_host=(
                os.getenv("REDIS_HOST", "127.0.0.1") or "127.0.0.1"
            ).strip(),
            redis_port=int(redis_port_raw),
            redis_password=os.getenv("REDIS_PASSWORD", "") or "",
            redis_db=int(redis_db_raw),
            lock_ttl=_env_float("LOCK_TTL", 1800.0),
        )

    def validate(self) -> None:
        if self.slots <= 0:
            raise ValueError("ADP_MAX_CONTAINERS 必须为正整数")
        if self.archive_backend not in ("local", "s3"):
            raise ValueError("ADP_SESSION_SLOT_ARCHIVE_BACKEND 仅支持 local/s3")
        if self.archive_backend == "s3" and not self.s3_bucket:
            raise ValueError("S3 归档需要 ADP_SESSION_SLOT_S3_BUCKET")
        if self.ledger_backend not in ("redis", "memory"):
            raise ValueError(
                "ADP_SESSION_SLOT_LEDGER 仅支持 redis 或 memory"
            )
        if self.lock_ttl <= 0:
            raise ValueError("ADP_SESSION_SLOT_LOCK_TTL 必须为正数")


def build_archive_store(config: SessionSlotConfig) -> SessionArchiveStore:
    """按配置构造会话归档存储端口；具体介质对槽位逻辑不可见。"""
    if config.archive_backend == "s3":
        return S3ArchiveStore(
            endpoint_url=config.s3_endpoint,
            bucket=config.s3_bucket,
            access_key=config.s3_access_key,
            secret_key=config.s3_secret_key,
            region=config.s3_region,
        )
    return LocalDirArchiveStore(config.archive_root)


class SessionSlotWorkspace:
    """在会话边界编排 stage-in/out 与槽位复用，后端无关。"""

    def __init__(
        self,
        *,
        config: SessionSlotConfig,
        manager: Any,
        archive: SessionArchiveStore | None = None,
        pool: SlotPool | None = None,
    ) -> None:
        self._config = config
        self._manager = manager
        self._archive = archive or build_archive_store(config)
        if pool is not None:
            self._pool = pool
        else:
            ledger = build_slot_ledger(
                backend=config.ledger_backend,
                slots=config.slots,
                tenant=config.tenant,
                redis_host=config.redis_host,
                redis_port=config.redis_port,
                redis_password=config.redis_password,
                redis_db=config.redis_db,
            )
            self._pool = SlotPool(
                slots=config.slots,
                archive=self._archive,
                workdir_root=config.workdir_root,
                sticky_idle_ttl=config.idle_ttl,
                tenant=config.tenant,
                on_clear_session=self._clear_session_files,
                on_stage_out=self._stage_out_via_backend,
                ledger=ledger,
                lock_ttl=config.lock_ttl,
            )
        # 会话 → workspace 引用，供归还时经沙箱后端清空会话子树。
        self._session_workspaces: dict[str, Any] = {}
        # 会话 → 激活参数，workspace 已关闭时经 manager 重新激活同一槽位。
        self._session_meta: dict[str, dict[str, Any]] = {}
        self._sweep_task: asyncio.Task | None = None

    async def _resolve_workspace(self, slot_index: int, session: str) -> Any | None:
        """取该会话的可用 workspace：缓存优先，失效则经 manager 重新激活。

        SDK 会话删除可能已关闭 workspace（is_alive=False、backend=None）；
        此时按 workspace_id 让 manager 重新激活同一槽位容器，拿到可用 backend。
        无 workspace 引用时返回 None，调用方退回宿主路径（原型场景）。
        """
        ws = self._session_workspaces.get(session)
        if ws is not None and hasattr(ws, "get_backend"):
            try:
                ws.get_backend()
                return ws
            except Exception:
                pass  # 已关闭，走下面的重新激活
        meta = self._session_meta.get(session)
        if meta is None:
            meta = await self._pool.session_meta(session)
        if meta is None:
            return None
        workspace_id = meta.get("workspace_id") or None
        return await self._manager.get_workspace(
            meta["user"],
            meta["agent"],
            session,
            workspace_id,
            physical_owner=self._physical_owner(slot_index),
            workspace_root=str(self._pool.slot_root(slot_index)),
        )

    async def _clear_session_files(self, slot_index: int, session: str) -> None:
        """经沙箱后端删除会话子树；无 workspace/后端不可用时退回宿主删除。

        容器内由 root 写入的文件（outputs/ 等）宿主无权删除，必须由工作区
        所有者（沙箱 backend）在容器内执行 ``rm -rf``。workspace 可能已在
        SDK 会话删除时关闭，此时按 workspace_id 让 manager 重新激活同一
        槽位容器再删。任一步失败抛异常，由 SlotPool 转 DEGRADED 不复用。
        """
        ws = await self._resolve_workspace(slot_index, session)
        if ws is None or not hasattr(ws, "get_backend"):
            self._clear_session_files_local(slot_index, session)
        else:
            await ws.get_backend().delete_path(ws.workdir)
        self._session_workspaces.pop(session, None)
        self._session_meta.pop(session, None)

    def _clear_session_files_local(self, slot_index: int, session: str) -> None:
        """宿主侧删除（原型/无沙箱后端场景）。"""
        source = self._pool.slot_root(slot_index) / "sessions" / session
        if source.is_dir():
            shutil.rmtree(source)

    async def _stage_out_via_backend(
        self, slot_index: int, session: str, agent: str, user: str
    ) -> None:
        """经沙箱后端读取会话工作区并写回归档（K8s 闭环的关键）。

        K8s 工作区在 Pod 的 PVC/EmptyDir 内，宿主读不到——必须由 workspace
        backend 在沙箱内 ``list_dir(recursive=True)`` + ``read_file`` 逐文件
        推回归档。无可用 workspace 时退回宿主路径（原型场景）。任一步失败抛
        异常，由 SlotPool 转 DEGRADED 不复用。
        """
        ws = await self._resolve_workspace(slot_index, session)
        key = self._archive_key(agent, user, session)
        if ws is None or not hasattr(ws, "get_backend"):
            await self._stage_out_local(slot_index, session, key)
            return
        backend = ws.get_backend()
        workdir = str(ws.workdir)
        for full_path in await backend.list_dir(workdir, recursive=True):
            rel = posixpath.relpath(str(full_path), workdir)
            data = await backend.read_file(str(full_path))
            await self._archive.put(key, rel, data)

    async def _stage_out_local(
        self, slot_index: int, session: str, key: str
    ) -> None:
        """宿主侧归档（原型/无沙箱后端场景）。"""
        source = self._pool.slot_root(slot_index) / "sessions" / session
        if not source.is_dir():
            return
        for path in source.rglob("*"):
            if path.is_file():
                rel = path.relative_to(source).as_posix()
                await self._archive.put(key, rel, path.read_bytes())

    async def _stage_in_via_backend(
        self,
        ws: Any,
        session: str,
        agent: str,
        user: str,
    ) -> None:
        """经沙箱后端从归档恢复会话工作区；无归档则 no-op。

        与 stage-out 对称：K8s 工作区宿主不可见，必须经 backend 写入沙箱。
        无可用 workspace（原型场景）时退回宿主路径。
        """
        key = self._archive_key(agent, user, session)
        if ws is None or not hasattr(ws, "get_backend"):
            await self._stage_in_local(session, key)
            return
        backend = ws.get_backend()
        workdir = str(ws.workdir)
        files = await self._archive.list(key)
        for rel in files:
            data = await self._archive.get(key, rel)
            if data is None:
                continue
            await backend.write_file(posixpath.join(workdir, rel), data)
        if not files:
            # 无归档也要保证会话工作目录存在：SDK 工具第一次写入前可能先列目录。
            await backend.exec_shell(["mkdir", "-p", workdir])

    async def _stage_in_local(self, session: str, key: str) -> None:
        """宿主侧恢复（原型/无沙箱后端场景）：建空目录并从归档还原文件。"""
        # 复用宿主目录布局：结构 slot-{i}/sessions/{sid}，由会话当前槽位定位。
        slot = await self._pool.session_slot(session)
        if slot is None:
            return
        target = self._pool.slot_root(slot.index) / "sessions" / session
        target.mkdir(parents=True, exist_ok=True)
        for rel in await self._archive.list(key):
            data = await self._archive.get(key, rel)
            if data is None:
                continue
            dest = target.joinpath(*rel.split("/"))
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)

    def _archive_key(self, agent: str, user: str, session: str) -> str:
        return archive_key(
            tenant=self._config.tenant,
            agent=agent,
            user=user,
            session=session,
        )

    @staticmethod
    def _physical_owner(index: int) -> str:
        """槽位维度的物理归属键：跨用户稳定，作为容器/PVC 的隔离边界。"""
        return f"session-slot:{index}"

    async def prewarm(self) -> dict[str, int]:
        """启动期按槽位数预建沙箱容器/Pod 并预热网关。

        对每个槽位用与真实会话相同的 ``physical_owner`` / ``workspace_root``
        调 manager，走与会话命中槽位时一致的路径：local_docker 建
        ``as-ws-slot-{i}`` 容器并起网关，k8s 建池 Pod 与共享 PVC。
        用合成会话身份，不占用槽位状态、不触发归档/stage-in；单个槽位失败
        只告警不阻断启动（容器可在会话首次命中时补建）。预热只为拉起容器
        与网关，合成会话目录无任何消费者，成功后立即删除，避免在每个槽位
        残留 ``sessions/slot_prewarm__-{i}`` 空壳。
        """
        token = uuid.uuid4().hex
        if not await self._pool.claim_prewarm(
            token, self._config.lock_ttl
        ):
            logger.info(
                "session slot prewarm skipped: another replica holds "
                "the prewarm lease"
            )
            return {"slots": self._config.slots, "containers": 0}
        created = 0
        try:
            for index in range(self._config.slots):
                session = f"{_PREWARM_IDENTITY}:{index}"
                try:
                    ws = await self._manager.get_workspace(
                        user_id=_PREWARM_IDENTITY,
                        agent_id=_PREWARM_IDENTITY,
                        session_id=session,
                        workspace_id=session,
                        physical_owner=self._physical_owner(index),
                        workspace_root=str(self._pool.slot_root(index)),
                    )
                    # 合成目录只用于触发容器/网关初始化，清掉它保留 shared/。
                    if hasattr(ws, "get_backend"):
                        await ws.get_backend().delete_path(ws.workdir)
                    created += 1
                except Exception:  # noqa: BLE001 - 单槽位失败不阻断启动
                    logger.warning(
                        "session slot prewarm failed: slot=%d", index,
                        exc_info=True,
                    )
        finally:
            await self._pool.finish_prewarm(token)
        logger.info(
            "session slot prewarm done: slots=%d created=%d",
            self._config.slots, created,
        )
        return {"slots": self._config.slots, "containers": created}

    async def get_workspace(
        self,
        *,
        user_id: str,
        agent: str,
        session_id: str,
        workspace_id: str | None = None,
        owner: str | None = None,
        quota: int = 0,
    ) -> Any:
        """激活会话：按 owner 配额占槽位 → 取沙箱 workspace → stage-in。

        ``owner`` 是配额分组键（业务场景 owner 或全局 ``debug``），``quota``
        是该分组的容器配额（0=不限）；未传 owner 时回退用 agent，兼容原型
        调用。stage-in 放在拿到 workspace 之后、返回之前，保证 SDK 工具第一
        次读写前数据就位；同一会话后续再次获取 workspace 跳过恢复，避免覆盖
        运行期尚未归档的新产物。
        """
        quota_owner = (owner or agent).strip() or agent
        already_bound = await self._pool.session_slot(session_id) is not None
        slot = await self._pool.acquire(
            owner=quota_owner,
            agent=agent,
            user=user_id or "anonymous",
            session=session_id,
            quota=quota,
            stage_in=False,
            workspace_id=workspace_id or "",
        )
        index = slot.index
        ws = await self._manager.get_workspace(
            user_id or "anonymous",
            agent,
            session_id,
            workspace_id,
            physical_owner=self._physical_owner(index),
            workspace_root=str(self._pool.slot_root(index)),
        )
        self._session_workspaces[session_id] = ws
        self._session_meta[session_id] = {
            "user": user_id or "anonymous",
            "agent": agent,
            "workspace_id": workspace_id or "",
        }
        if not already_bound:
            await self._stage_in_via_backend(
                ws, session_id, agent, user_id or "anonymous"
            )
        self._ensure_sweeper()
        return ws

    async def release_session(self, session_id: str) -> None:
        """会话关闭：stage-out 并清空槽位会话子树，槽位转 IDLE 供复用。"""
        await self._pool.release(session=session_id)

    async def touch_session(self, session_id: str) -> None:
        """run 心跳刷新会话所在槽位活跃时间。"""
        if session_id:
            await self._pool.touch_session(session_id)

    async def sweep(self) -> int:
        """回收超时槽位；返回回收数量。"""
        return await self._pool.sweep()

    async def snapshot(self) -> list[dict[str, Any]]:
        """槽位状态快照（验证与排障用）。"""
        return await self._pool.snapshot()

    def _ensure_sweeper(self) -> None:
        if self._sweep_task is not None and not self._sweep_task.done():
            return
        self._sweep_task = asyncio.create_task(self._sweep_loop())

    async def _sweep_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self._config.sweep_interval)
                try:
                    await self._pool.sweep()
                except Exception:  # noqa: BLE001 - 单轮失败不终止后台回收
                    logger.warning(
                        "session slot sweep iteration failed", exc_info=True
                    )
        except asyncio.CancelledError:
            raise

    async def close(self) -> None:
        if self._sweep_task is not None:
            self._sweep_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._sweep_task
            self._sweep_task = None
        await self._pool.close()


_runtime: SessionSlotWorkspace | None = None
_runtime_marker: Any = None


def slot_mode_enabled() -> bool:
    return SessionSlotConfig.from_env().enabled


async def prewarm_session_slots() -> dict[str, int]:
    """启动期预热槽位池（槽位模式开启时生效）。

    manager 未初始化时按配置后端惰性建单例；槽位模式关闭或后端不支持时
    返回零计数。只建容器/Pod，不占槽位状态、不读归档。
    """
    from ..workspace.workspace_k8s import _manager_for_config

    if not slot_mode_enabled():
        return {"slots": 0, "containers": 0}
    manager = _manager_for_config()
    runtime = get_session_slot_workspace(manager)
    if runtime is None:
        return {"slots": 0, "containers": 0}
    return await runtime.prewarm()


def get_session_slot_workspace(manager: Any) -> SessionSlotWorkspace | None:
    """获取（必要时构造）进程内单例；关闭时返回 None，不触发任何副作用。"""
    global _runtime, _runtime_marker
    config = SessionSlotConfig.from_env()
    if not config.enabled:
        return None
    marker = (config, id(manager))
    if _runtime is not None and _runtime_marker == marker:
        return _runtime
    config.validate()
    _runtime = SessionSlotWorkspace(config=config, manager=manager)
    _runtime_marker = marker
    logger.info(
        "session slot workspace enabled: slots=%d ttl=%.0fs archive=%s "
        "ledger=%s",
        config.slots,
        config.idle_ttl,
        config.archive_backend,
        config.ledger_backend,
    )
    return _runtime


async def touch_session_slot(session_id: str) -> None:
    """run 心跳刷新槽位账本活跃时间；未启用槽位模式时 no-op。"""
    runtime = _runtime
    if runtime is None or not session_id:
        return
    try:
        await runtime.touch_session(session_id)
    except Exception:  # noqa: BLE001 - 心跳失败不阻断 run
        logger.warning(
            "session slot heartbeat failed (session=%r)",
            session_id,
            exc_info=True,
        )


def release_session_slot(session_id: str) -> None:
    """会话删除钩子调用；未开启槽位模式或未初始化则 no-op。"""
    if _runtime is None or not session_id:
        return
    try:
        asyncio.get_running_loop().create_task(
            _runtime.release_session(session_id)
        )
    except RuntimeError:  # 无事件循环（如同步单测）时忽略
        logger.debug("session slot release skipped: no running loop")


async def close_session_slot_workspace() -> None:
    global _runtime, _runtime_marker
    runtime, _runtime, _runtime_marker = _runtime, None, None
    if runtime is not None:
        await runtime.close()


__all__ = [
    "SessionSlotConfig",
    "SessionSlotWorkspace",
    "build_archive_store",
    "slot_mode_enabled",
    "prewarm_session_slots",
    "get_session_slot_workspace",
    "release_session_slot",
    "touch_session_slot",
    "close_session_slot_workspace",
]
