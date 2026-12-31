"""场景接入协议：平台侧与场景实现之间的最小契约。

具体场景（如深度研究）在自己的仓库实现这些协议，平台侧只提供通用机制，
不持有场景业务。所有字段使用字符串/字典，避免把某场景的事件名固化到平台。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class IdentityMapping:
    """GUWP 身份到场景用户字段的映射声明。"""

    id_field: str = "id"
    name_field: str = "name"
    account_field: str = "account"
    permissions_field: str = "permissions"

    def map(self, auth_payload: dict[str, Any]) -> dict[str, Any]:
        return {
            self.id_field: auth_payload.get("userId", ""),
            self.name_field: auth_payload.get("loginName", ""),
            self.account_field: auth_payload.get("loginName", ""),
            self.permissions_field: list(auth_payload.get("permissions") or []),
        }


@dataclass(frozen=True)
class EventMapping:
    """AG-UI 事件到场景事件的映射声明。

    ``mapping`` 的键为 AG-UI 事件类型，值为场景事件名；``payload_fields``
    声明需要从 AG-UI 事件复制到场景事件的字段。场景实现提供具体表，
    平台侧不内置任何场景事件名。
    """

    mapping: dict[str, str] = field(default_factory=dict)
    payload_fields: tuple[str, ...] = ("delta", "messageId", "toolCallId")

    def translate(self, event_type: str, payload: dict[str, Any]) -> str | None:
        return self.mapping.get(event_type)

    def build_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {key: payload[key] for key in self.payload_fields if key in payload}


@dataclass(frozen=True)
class TaskStateSpec:
    """场景任务状态机的字段声明。

    平台抽象只约束状态流转接口，具体状态名由场景给出。

    ``transitions`` 为「动作 → {当前状态: 目标状态}」流转表，动作名与状态名
    均由场景声明；``state_field`` 是任务记录中承载状态的字段名。
    """

    states: tuple[str, ...]
    initial: str
    terminal: tuple[str, ...]
    transitions: dict[str, dict[str, str]] = field(default_factory=dict)
    state_field: str = "status"

    def is_terminal(self, state: str) -> bool:
        return state in self.terminal


class SceneContract(Protocol):
    """场景实现必须提供的协议。"""

    @property
    def scene_code(self) -> str:
        """场景码（ELLM 场景码），用于场景身份、智能体绑定与版本归属。"""

    @property
    def agent_code(self) -> str:
        """平台分配的固定智能体 ID；场景只引用，不修改配置。"""

    @property
    def events(self) -> EventMapping:
        """AG-UI → 场景事件映射表。"""

    @property
    def task_states(self) -> TaskStateSpec:
        """场景任务状态机声明。"""

    @property
    def identity(self) -> IdentityMapping:
        """GUWP → 场景用户字段映射。"""
