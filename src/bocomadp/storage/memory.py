"""进程内平台元数据仓储（测试与本地过渡用）。

接口与 MySQL 实现一致，生产通过 ``BOCOMADP_STORAGE_BACKEND=mysql`` 切换。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from .contracts import PlatformRepository


def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class InMemoryRepository:
    """线程/协程安全的内存仓储。"""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._identities: dict[str, dict[str, Any]] = {}
        self._bindings: dict[tuple[str, str], dict[str, Any]] = {}
        self._versions: dict[tuple[str, str], dict[str, Any]] = {}

    async def upsert_identity(
        self, agent_code: str, sdk_agent_id: str, name: str
    ) -> dict[str, Any]:
        async with self._lock:
            now = _utc_now().isoformat(timespec="seconds")
            existing = self._identities.get(agent_code)
            record = {
                "agent_code": agent_code,
                "sdk_agent_id": sdk_agent_id,
                "name": name,
                "created_at": (existing or {}).get("created_at", now),
                "updated_at": now,
            }
            self._identities[agent_code] = record
            return dict(record)

    async def get_identity(self, agent_code: str) -> dict[str, Any] | None:
        async with self._lock:
            record = self._identities.get(agent_code)
            return dict(record) if record else None

    async def get_binding(
        self, scene_code: str, agent_code: str
    ) -> dict[str, Any] | None:
        async with self._lock:
            record = self._bindings.get((scene_code, agent_code))
            return dict(record) if record else None

    async def get_bindings(self, scene_code: str) -> list[dict[str, Any]]:
        async with self._lock:
            return [
                dict(record)
                for (scene, _), record in self._bindings.items()
                if scene == scene_code
            ]

    async def bind_scene(
        self, scene_code: str, agent_code: str, version_no: str
    ) -> dict[str, Any]:
        async with self._lock:
            record = {
                "scene_code": scene_code,
                "agent_code": agent_code,
                "version_no": version_no,
                "updated_at": _utc_now().isoformat(timespec="seconds"),
            }
            self._bindings[(scene_code, agent_code)] = record
            return dict(record)

    async def add_version(
        self,
        agent_code: str,
        version_no: str,
        scene_code: str,
        payload: dict[str, Any],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            record = {
                "agent_code": agent_code,
                "version_no": version_no,
                "scene_code": scene_code,
                "payload": dict(payload),
                "published": False,
                "created_at": (now or _utc_now()).isoformat(timespec="seconds"),
            }
            self._versions[(agent_code, version_no)] = record
            return dict(record)

    async def get_version(
        self, agent_code: str, version_no: str
    ) -> dict[str, Any] | None:
        async with self._lock:
            record = self._versions.get((agent_code, version_no))
            return dict(record) if record else None

    async def list_versions(self, agent_code: str) -> list[dict[str, Any]]:
        async with self._lock:
            return [
                dict(record)
                for (code, _), record in self._versions.items()
                if code == agent_code
            ]

    async def list_all_versions(self) -> list[dict[str, Any]]:
        async with self._lock:
            return [dict(record) for record in self._versions.values()]

    async def list_bindings(self) -> list[dict[str, Any]]:
        async with self._lock:
            return [dict(record) for record in self._bindings.values()]

    async def mark_version_published(
        self, agent_code: str, version_no: str
    ) -> None:
        async with self._lock:
            for (code, _), record in self._versions.items():
                if code == agent_code:
                    record["published"] = record["version_no"] == version_no

    async def attach_package(
        self, agent_code: str, version_no: str, package: dict[str, Any]
    ) -> None:
        async with self._lock:
            key = (agent_code, version_no)
            if key not in self._versions:
                raise KeyError(f"version not found: {agent_code}@{version_no}")
            self._versions[key]["package"] = dict(package)

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def close(self) -> None:
        return None


def new_repository(backend: str = "memory") -> PlatformRepository:
    """按后端标识构造仓储。"""
    if backend == "memory":
        return InMemoryRepository()
    if backend == "mysql":
        from .mysql import MySqlRepository

        return MySqlRepository()
    raise ValueError(f"unknown storage backend: {backend}")
