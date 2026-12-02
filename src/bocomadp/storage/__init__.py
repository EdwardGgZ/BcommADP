"""平台持久化基础设施。

域层只依赖 :class:`PlatformRepository` 契约，生产默认 MySQL，
测试与本地过渡使用内存实现。JSON 实现保留兼容旧调用。
"""

from .contracts import PlatformRepository
from .json_store import JsonFileStore
from .memory import InMemoryRepository, new_repository

__all__ = [
    "InMemoryRepository",
    "JsonFileStore",
    "PlatformRepository",
    "new_repository",
]
