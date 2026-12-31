"""通用场景事件映射与 SSE 重放（框架层，不含任何场景事件名）。

场景提供 :class:`~bocomadp.scenarios.contracts.EventMapping` 数据表，本模块负责：

- 把 AG-UI 事件按映射表翻译为场景声明的事件类型；
- 保留事件 ``id``，按作用域维护有界重放窗口，支持 ``Last-Event-ID`` 续传；
- 把场景事件序列化为标准 SSE 文本。
"""

from __future__ import annotations

import json
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from .contracts import EventMapping


@dataclass(frozen=True)
class SceneEvent:
    """映射后的场景事件。"""

    id: str
    event: str
    data: dict[str, Any]


class SceneEventMapper:
    """按场景映射表把 AG-UI 事件转换为场景事件。"""

    def __init__(self, mapping: EventMapping) -> None:
        self._mapping = mapping

    def map(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        event_id: str,
    ) -> SceneEvent | None:
        """未在映射表中声明的事件返回 ``None``。"""
        name = self._mapping.translate(event_type, payload)
        if name is None:
            return None
        return SceneEvent(
            id=str(event_id),
            event=name,
            data=self._mapping.build_payload(payload),
        )


class EventReplayBuffer:
    """按作用域保存最近场景事件的有界重放窗口。"""

    def __init__(self, max_events: int = 1024) -> None:
        if max_events <= 0:
            raise ValueError("max_events 必须大于 0")
        self._max_events = max_events
        self._events: OrderedDict[tuple[str, str], SceneEvent] = OrderedDict()

    def append(self, scope: str, event: SceneEvent) -> None:
        key = (scope, event.id)
        self._events[key] = event
        self._events.move_to_end(key)
        while len(self._events) > self._max_events:
            self._events.popitem(last=False)

    def replay(
        self, scope: str, last_event_id: str | None = None
    ) -> list[SceneEvent]:
        """返回作用域内的事件；给定 ``last_event_id`` 时返回其后的事件。

        ``last_event_id`` 不在窗口中（例如已被淘汰）时返回窗口内全部事件，
        避免客户端错过后续事件。
        """
        events = [event for (item_scope, _), event in self._events.items() if item_scope == scope]
        if not last_event_id:
            return events
        for index, event in enumerate(events):
            if event.id == last_event_id:
                return events[index + 1 :]
        return events


def encode_sse(event: SceneEvent) -> str:
    """把场景事件编码为 SSE 文本帧（保留 ``id:``）。"""
    data = json.dumps(event.data, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event.id}\nevent: {event.event}\ndata: {data}\n\n"


class SceneEventStream:
    """组合事件映射、重放窗口与 SSE 编码的场景事件流。"""

    def __init__(self, mapping: EventMapping, *, max_events: int = 1024) -> None:
        self._mapper = SceneEventMapper(mapping)
        self._replay = EventReplayBuffer(max_events=max_events)

    def publish(
        self,
        scope: str,
        event_type: str,
        payload: dict[str, Any],
        *,
        event_id: str,
    ) -> SceneEvent | None:
        """映射并记录一条事件；未映射事件不入窗口。"""
        event = self._mapper.map(event_type, payload, event_id=event_id)
        if event is not None:
            self._replay.append(scope, event)
        return event

    def replay(
        self, scope: str, last_event_id: str | None = None
    ) -> list[SceneEvent]:
        return self._replay.replay(scope, last_event_id)

    def replay_sse(
        self, scope: str, last_event_id: str | None = None
    ) -> str:
        """按 ``Last-Event-ID`` 产出重放 SSE 文本。"""
        return "".join(
            encode_sse(event)
            for event in self._replay.replay(scope, last_event_id)
        )
