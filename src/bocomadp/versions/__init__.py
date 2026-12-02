"""智能体版本域：版本生成、快照存储与场景切换。

版本号格式 vYYYYMMDD.N，同日同 agent 递增、跨日重置。
SDK 原地覆盖配置且无历史表，本域为平台侧版本真源。
"""

from .models import VERSION_PATTERN, VersionError, next_version
from .service import AgentVersionService, AgentVersionServiceError
from .store import VersionStore

__all__ = [
    "VERSION_PATTERN",
    "AgentVersionService",
    "AgentVersionServiceError",
    "VersionError",
    "VersionStore",
    "next_version",
]
