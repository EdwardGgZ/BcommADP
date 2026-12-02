"""平台本地持久化基础设施。

当前使用 JSON 文件实现，生产可替换为业务库；各域只依赖 Store 接口。
"""

from .json_store import JsonFileStore

__all__ = ["JsonFileStore"]
