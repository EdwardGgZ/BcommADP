"""线程安全的 JSON 文件存储基类。

子类通过 ``default_data()`` 声明初始数据结构，通过 ``env_var`` /
``default_filename`` 指定存储位置。读写使用临时文件替换，避免半写入。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any


class JsonFileStore:
    """JSON 文件持久化基类。"""

    env_var: str = ""
    default_filename: str = "store.json"

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or Path(
            os.getenv(
                self.env_var,
                str(Path.cwd() / "runtime" / self.default_filename),
            )
        )
        self._lock = threading.Lock()
        data = self._load()
        self._data = self._normalize(data)

    @staticmethod
    def default_data() -> dict[str, Any]:
        """子类返回的初始数据结构。"""
        return {}

    @classmethod
    def _normalize(cls, data: dict[str, Any]) -> dict[str, Any]:
        default = cls.default_data()
        for key, value in default.items():
            if not isinstance(data.get(key), type(value)):
                data[key] = value
        return data

    def _load(self) -> dict[str, Any]:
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
            json.dumps(self._data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(self._path)
