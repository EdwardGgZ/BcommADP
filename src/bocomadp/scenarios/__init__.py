"""通用场景接入契约（平台侧）。

本包只定义场景与平台之间的协议，不含任何具体场景的路由、事件名、
状态字段或业务枚举。场景实现放在场景自己的仓库，通过 HTTP 接入平台。
"""

from .contracts import (
    EventMapping,
    IdentityMapping,
    SceneContract,
    TaskStateSpec,
)
from .locks import scene_lock
from .naming import NamingError, assert_no_version_suffix, scene_agent_code
from .registry import SceneRegistry

__all__ = [
    "EventMapping",
    "IdentityMapping",
    "NamingError",
    "SceneContract",
    "SceneRegistry",
    "TaskStateSpec",
    "assert_no_version_suffix",
    "scene_agent_code",
    "scene_lock",
]
