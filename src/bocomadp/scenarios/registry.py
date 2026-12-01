"""场景到智能体的绑定注册（平台侧）。

业务场景码 → 固定 agent_id 的幂等绑定。存储使用本地 JSON 文件，
生产可替换为业务侧表；接口不变。平台只管绑定，不持有场景业务。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any


class SceneRegistry:
    """线程安全的场景绑定注册。"""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or Path(
            __import__("os").getenv(
                "BOCOMADP_SCENE_REGISTRY",
                str(Path.cwd() / "runtime" / "scene_registry.json"),
            )
        )
        self._lock = threading.Lock()
        self._bindings: dict[str, dict[str, Any]] = self._load()

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self._path.is_file():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(self._bindings, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(self._path)

    def get(self, scene_code: str) -> dict[str, Any] | None:
        with self._lock:
            return self._bindings.get(scene_code)

    def bind(self, scene_code: str, record: dict[str, Any]) -> dict[str, Any]:
        """幂等绑定：已存在则直接返回既有记录。"""
        with self._lock:
            if scene_code in self._bindings:
                return self._bindings[scene_code]
            self._bindings[scene_code] = record
            self._save()
            return record

    def list(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return dict(self._bindings)
