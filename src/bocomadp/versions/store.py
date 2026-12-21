"""版本快照存储。

本存储只负责版本记录；场景绑定由 versions/service.py 经 PlatformRepository
写入 platform_scene_binding 真源，不由本模块管理。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from ..storage import JsonFileStore
from .models import VersionError, next_version


class VersionStore(JsonFileStore):
    """智能体版本记录存储。"""

    env_var = "BOCOMADP_VERSION_STORE"
    default_filename = "agent_versions.json"

    @staticmethod
    def default_data() -> dict[str, Any]:
        return {"versions": {}}

    @property
    def _versions(self) -> dict[str, list[dict[str, Any]]]:
        return self._data["versions"]

    def add(
        self,
        agent_code: str,
        payload: dict[str, Any],
        *,
        scene_code: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """新增版本，返回版本记录。"""
        with self._lock:
            items = self._versions.setdefault(agent_code, [])
            version_no = next_version(
                [str(i.get("version_no", "")) for i in items], now=now
            )
            record = {
                "agent_code": agent_code,
                "version_no": version_no,
                "scene_code": scene_code,
                "payload": dict(payload),
                "published": False,
                "created_at": (now or datetime.now()).isoformat(timespec="seconds"),
            }
            items.append(record)
            self._save()
            return record

    def has_versions(self, agent_code: str) -> bool:
        with self._lock:
            return bool(self._versions.get(agent_code))

    def get_version(self, agent_code: str, version_no: str) -> dict[str, Any]:
        with self._lock:
            for item in self._versions.get(agent_code, []):
                if str(item.get("version_no")) == version_no:
                    return dict(item)
        raise VersionError(f"version not found: {agent_code}@{version_no}")

    def list_versions(self, agent_code: str) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._versions.get(agent_code, [])]

    def list_all(self) -> list[list[dict[str, Any]]]:
        """列出全部 agent 的版本记录（按 agent 分组）。"""
        with self._lock:
            return [
                [dict(item) for item in records]
                for records in self._versions.values()
            ]

    def attach_package(
        self, agent_code: str, version_no: str, package: dict[str, Any]
    ) -> None:
        """为指定版本附加完整配置包。"""
        with self._lock:
            for item in self._versions.get(agent_code, []):
                if str(item.get("version_no")) == version_no:
                    item["package"] = package
                    self._save()
                    return
        raise VersionError(f"version not found: {agent_code}@{version_no}")
