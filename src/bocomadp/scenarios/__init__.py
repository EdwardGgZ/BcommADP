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
from .event_map import (
    EventReplayBuffer,
    SceneEvent,
    SceneEventMapper,
    SceneEventStream,
    encode_sse,
)
from .locks import scene_lock
from .naming import (
    UNSCOPED_SCENE,
    NamingError,
    assert_no_version_suffix,
    generated_agent_code,
    normalize_scene_code,
    scene_agent_code,
)
from .task_state import (
    TaskStateError,
    TaskStateMachine,
    TaskStateStore,
)
__all__ = [
    "EventMapping",
    "EventReplayBuffer",
    "IdentityMapping",
    "NamingError",
    "SceneContract",
    "SceneEvent",
    "SceneEventMapper",
    "SceneEventStream",
    "TaskStateError",
    "TaskStateMachine",
    "TaskStateSpec",
    "TaskStateStore",
    "UNSCOPED_SCENE",
    "assert_no_version_suffix",
    "encode_sse",
    "generated_agent_code",
    "normalize_scene_code",
    "scene_agent_code",
    "scene_lock",
]
