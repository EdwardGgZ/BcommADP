"""场景级并发控制。

按 scene_code 粒度加锁，保证单进程内「检查 → 创建 → 绑定」原子执行。
多副本部署由 SDK agent_code 唯一约束（409）兜底幂等。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from threading import Lock

_locks: dict[str, Lock] = {}
_registry_lock = Lock()


@contextmanager
def scene_lock(scene_code: str) -> Iterator[None]:
    """获取指定场景的独占锁。"""
    with _registry_lock:
        lock = _locks.setdefault(scene_code, Lock())
    with lock:
        yield
