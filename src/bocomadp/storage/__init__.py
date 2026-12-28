"""平台持久化基础设施。

域层只依赖 :class:`PlatformRepository` 契约，生产默认 MySQL，
测试与本地过渡使用内存实现。JSON 实现保留兼容旧调用。
"""

from .contracts import PlatformRepository
from .json_store import JsonFileStore
from .memory import InMemoryRepository, new_repository

_repository: PlatformRepository | None = None


def get_repository() -> PlatformRepository:
    """进程内共享的仓储单例，避免每次请求新建数据库连接池。

    MySQL 后端持有一个长生命周期 session/连接池；每次请求新建仓储且不关闭
    会让连接靠 GC 回收，触发 SQLAlchemy non-checked-in connection 告警。
    """
    global _repository
    if _repository is None:
        from ..config import PlatformSettings

        _repository = new_repository(PlatformSettings.from_env().storage_backend)
    return _repository


async def close_repository() -> None:
    """关停时释放已创建的仓储连接，未创建则不新建。"""
    global _repository
    repo, _repository = _repository, None
    if repo is not None:
        await repo.close()


def reset_repository() -> None:
    """测试用：重置单例（调用方需自行关闭旧实例）。"""
    global _repository
    _repository = None


__all__ = [
    "InMemoryRepository",
    "JsonFileStore",
    "PlatformRepository",
    "close_repository",
    "get_repository",
    "new_repository",
    "reset_repository",
]
