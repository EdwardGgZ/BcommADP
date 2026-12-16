"""平台级运营监控服务。

指标来源：
- Agent 总数、已发布/未发布：复用 ``AgentService.list_agents`` 的平台契约
  视图（已排除内置智能体，与用户可见列表同源同口径）；
- 活跃应用、活跃用户、调用次数：``/api/sessions``；
- 对话轮数、模型调用次数：``/api/sessions/{id}/messages``。

平台不复制 SDK 数据，也不把 SDK 字段直接暴露给前端；这里统一转换为
业务概览页面约定的 ``total_agents`` / ``days`` 契约。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any, Protocol

from .agent_service import AgentService


class MonitorSdkClient(Protocol):
    """报表所需的 SDK 原生读取端口。"""

    async def list_agents(
        self, *, limit: int = 100, offset: int = 0, keyword: str | None = None
    ) -> Any: ...

    async def list_sdk_sessions(
        self, *, limit: int = 1000, offset: int = 0
    ) -> Any: ...

    async def list_session_messages(
        self, session_id: str, *, limit: int = 1000
    ) -> Any: ...


class MonitorService:
    """汇总平台侧运营指标；agent 口径复用 AgentService，不直读 SDK 原始字典。"""

    def __init__(self, client: MonitorSdkClient) -> None:
        self.client = client
        self.agents = AgentService(client)  # type: ignore[arg-type]

    @staticmethod
    def _day(value: Any) -> str:
        return str(value)[:10]

    @staticmethod
    def _range(
        *,
        start: date | None,
        end: date | None,
        days: int,
        now: datetime,
    ) -> tuple[date, date]:
        if start is not None and end is not None:
            return start, end
        last = end or now.date()
        return last - timedelta(days=days - 1), last

    async def _collect(
        self,
        *,
        start: date,
        end: date,
        agent_code: str | None,
        allowed_agents: set[str] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
        result = await self.client.list_sdk_sessions(limit=1000)
        sessions = [dict(item) for item in result if isinstance(item, dict)]
        selected: list[dict[str, Any]] = []
        for session in sessions:
            day = date.fromisoformat(self._day(session.get("createdAt")))
            if not start <= day <= end:
                continue
            if agent_code is not None and session.get("agentCode") != agent_code:
                continue
            if (
                allowed_agents is not None
                and str(session.get("agentCode") or "") not in allowed_agents
            ):
                continue
            selected.append(session)

        messages: dict[str, list[dict[str, Any]]] = {}
        for session in selected:
            items = await self.client.list_session_messages(str(session["id"]))
            messages[str(session["id"])] = [
                dict(item) for item in items if isinstance(item, dict)
            ]
        return selected, messages

    async def _visible_agents(
        self, owner: str | None
    ) -> tuple[list[dict[str, Any]], set[str] | None]:
        result = await self.agents.list_agents(limit=1000, owner=owner)
        agents = [dict(item) for item in result.get("items", [])]
        if owner is None:
            return agents, None
        return agents, {
            str(item.get("agent_code") or "")
            for item in agents
            if str(item.get("agent_code") or "")
        }

    async def overview(
        self,
        *,
        start: date | None = None,
        end: date | None = None,
        agent_code: str | None = None,
        days: int = 30,
        now: datetime | None = None,
        owner: str | None = None,
    ) -> dict[str, Any]:
        current = now or datetime.now()
        first, last = self._range(
            start=start, end=end, days=days, now=current
        )
        agents, allowed_agents = await self._visible_agents(owner)
        sessions, _ = await self._collect(
            start=first,
            end=last,
            agent_code=agent_code,
            allowed_agents=allowed_agents,
        )
        return {
            "total_agents": len(agents),
            "published_agents": sum(
                1 for item in agents if item.get("status") == 1
            ),
            "unpublished_agents": sum(
                1 for item in agents if item.get("status") != 1
            ),
            "active_agents": len(
                {session.get("agentCode") for session in sessions}
            ),
            "active_users": len({session.get("userId") for session in sessions}),
            "call_count": len(sessions),
        }

    async def trend(
        self,
        *,
        start: date | None = None,
        end: date | None = None,
        agent_code: str | None = None,
        days: int = 30,
        now: datetime | None = None,
        owner: str | None = None,
    ) -> dict[str, Any]:
        current = now or datetime.now()
        first, last = self._range(
            start=start, end=end, days=days, now=current
        )
        _, allowed_agents = await self._visible_agents(owner)
        sessions, messages = await self._collect(
            start=first,
            end=last,
            agent_code=agent_code,
            allowed_agents=allowed_agents,
        )
        by_day: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "session_count": 0,
                "active_users": set(),
                "user_turns": 0,
                "model_calls": 0,
            }
        )
        for session in sessions:
            day = self._day(session.get("createdAt"))
            entry = by_day[day]
            entry["session_count"] += 1
            entry["active_users"].add(session.get("userId"))
            for message in messages.get(str(session["id"]), []):
                if message.get("role") == "user":
                    entry["user_turns"] += 1
                elif message.get("role") == "assistant":
                    entry["model_calls"] += 1

        day_list: list[dict[str, Any]] = []
        cursor = first
        while cursor <= last:
            day = cursor.isoformat()
            entry = by_day.get(day)
            day_list.append(
                {
                    "date": day,
                    "session_count": entry["session_count"] if entry else 0,
                    "active_users": len(entry["active_users"]) if entry else 0,
                    "user_turns": entry["user_turns"] if entry else 0,
                    "model_calls": entry["model_calls"] if entry else 0,
                }
            )
            cursor += timedelta(days=1)
        return {"days": day_list}
