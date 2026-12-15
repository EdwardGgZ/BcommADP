"""场景到智能体的绑定注册（平台侧）。

场景码 → 固定 agent_code + 版本号的唯一绑定真源。
继承通用 JSON 存储，生产可替换为业务库；接口不变。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..storage import JsonFileStore


class SceneRegistry(JsonFileStore):
    """线程安全的场景绑定注册。"""

    env_var = "BOCOMADP_SCENE_REGISTRY"
    default_filename = "scene_registry.json"

    @staticmethod
    def default_data() -> dict[str, Any]:
        return {"bindings": {}}

    @property
    def _bindings(self) -> dict[str, dict[str, Any]]:
        return self._data["bindings"]

    def get(self, scene_code: str) -> dict[str, Any] | None:
        with self._lock:
            binding = self._bindings.get(scene_code)
            return dict(binding) if binding else None

    def bind(self, scene_code: str, record: dict[str, Any]) -> dict[str, Any]:
        """幂等绑定：已存在则直接返回既有记录。"""
        with self._lock:
            if scene_code in self._bindings:
                return dict(self._bindings[scene_code])
            self._bindings[scene_code] = dict(record)
            self._save()
            return dict(self._bindings[scene_code])

    def update(self, scene_code: str, record: dict[str, Any]) -> dict[str, Any]:
        """覆盖更新绑定（用于版本切换）。"""
        with self._lock:
            self._bindings[scene_code] = dict(record)
            self._save()
            return dict(self._bindings[scene_code])

    def list(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._bindings.items()}
