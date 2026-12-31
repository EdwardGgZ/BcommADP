"""通用任务状态机抽象（框架层，具体状态与字段由场景声明）。

场景用 :class:`~bocomadp.scenarios.contracts.TaskStateSpec` 声明状态集合、
初始/终止状态、状态字段名与动作流转表；本模块提供建任务/确认/执行/追问/
取消/重试的通用动作接口与存储协议，不包含任何场景业务。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from .contracts import TaskStateSpec


class TaskStateError(ValueError):
    """任务不存在或状态流转不合法。"""


@runtime_checkable
class TaskStateStore(Protocol):
    """任务记录存储协议，由场景提供持久化实现。"""

    async def load(
        self, scene_code: str, task_id: str
    ) -> dict[str, Any] | None: ...

    async def save(
        self, scene_code: str, task_id: str, record: dict[str, Any]
    ) -> None: ...


class TaskStateMachine:
    """按场景声明执行通用任务动作的状态机。"""

    def __init__(
        self,
        *,
        scene_code: str,
        spec: TaskStateSpec,
        store: TaskStateStore,
    ) -> None:
        self.scene_code = scene_code
        self.spec = spec
        self.store = store

    async def get(self, task_id: str) -> dict[str, Any] | None:
        return await self.store.load(self.scene_code, task_id)

    async def create(
        self, task_id: str, fields: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """建任务：以场景声明的初始状态保存新任务。"""
        if await self.get(task_id) is not None:
            raise TaskStateError(f"任务已存在: {task_id}")
        record = dict(fields or {})
        record[self.spec.state_field] = self.spec.initial
        await self.store.save(self.scene_code, task_id, record)
        return record

    async def apply(self, task_id: str, action: str) -> dict[str, Any]:
        """按流转表执行场景声明的动作。"""
        record = await self.get(task_id)
        if record is None:
            raise TaskStateError(f"任务不存在: {task_id}")
        current = record.get(self.spec.state_field)
        if current not in self.spec.states:
            raise TaskStateError(f"未知任务状态: {current!r}")
        transitions = self.spec.transitions.get(action)
        target = transitions.get(str(current)) if transitions else None
        if target is None:
            raise TaskStateError(
                f"状态 {current!r} 不支持动作 {action!r}"
            )
        if target not in self.spec.states:
            raise TaskStateError(
                f"动作 {action!r} 的目标状态未声明: {target!r}"
            )
        record[self.spec.state_field] = target
        await self.store.save(self.scene_code, task_id, record)
        return record

    async def confirm(self, task_id: str) -> dict[str, Any]:
        return await self.apply(task_id, "confirm")

    async def execute(self, task_id: str) -> dict[str, Any]:
        return await self.apply(task_id, "execute")

    async def follow_up(self, task_id: str) -> dict[str, Any]:
        return await self.apply(task_id, "follow_up")

    async def cancel(self, task_id: str) -> dict[str, Any]:
        return await self.apply(task_id, "cancel")

    async def retry(self, task_id: str) -> dict[str, Any]:
        return await self.apply(task_id, "retry")
