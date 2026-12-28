"""平台监控服务单元测试。"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any
from unittest import TestCase

from bocomadp.api import envelope
from bocomadp.services.monitor_service import MonitorService


class FakeSdkClient:
    """报表所需的 SDK 读取端口；list_agents 返回 SDK 原始驼峰形态。"""

    def __init__(self) -> None:
        self.agents = [
            {"agentCode": "active", "status": 1},
            {"agentCode": "draft", "status": 0},
        ]
        self.sessions = [
            {
                "id": "s1",
                "userId": "u1",
                "agentCode": "active",
                "createdAt": "2026-12-02T10:00:00",
            }
        ]
        self.messages = {
            "s1": [
                {"role": "user", "content": "你好"},
                {"role": "assistant", "content": "你好"},
            ]
        }

    async def list_agents(self, **_: Any) -> dict[str, Any]:
        return {"items": self.agents, "total": len(self.agents)}

    async def list_sdk_sessions(self, **_: Any) -> list[dict[str, Any]]:
        return self.sessions

    async def list_session_messages(
        self, session_id: str, **_: Any
    ) -> list[dict[str, Any]]:
        return self.messages.get(session_id, [])


class EnvelopeTests(TestCase):
    def test_success_envelope(self):
        self.assertEqual(
            envelope({"a": 1}),
            {"code": 0, "message": "ok", "data": {"a": 1}},
        )


class MonitorServiceTests(TestCase):
    def test_overview_kpi_contract(self):
        async def scenario() -> dict:
            return await MonitorService(FakeSdkClient()).overview(
                start=date(2026, 12, 1),
                end=date(2026, 12, 3),
            )

        data = asyncio.run(scenario())
        self.assertEqual(data["total_agents"], 2)
        self.assertEqual(data["published_agents"], 1)
        self.assertEqual(data["unpublished_agents"], 1)
        self.assertEqual(data["active_agents"], 1)
        self.assertEqual(data["active_users"], 1)
        self.assertEqual(data["call_count"], 1)

    def test_overview_excludes_builtin_agent_from_kpi(self):
        client = FakeSdkClient()
        client.agents = [
            {"agentCode": "active", "status": 1},
            {"agentCode": "_agent-creator", "status": 1},
            {"agentCode": "_ops-assistant", "status": 1},
        ]

        async def scenario() -> dict:
            return await MonitorService(client).overview(
                start=date(2026, 12, 1),
                end=date(2026, 12, 3),
            )

        data = asyncio.run(scenario())
        self.assertEqual(data["total_agents"], 1)
        self.assertEqual(data["published_agents"], 1)

    def test_trend_fields(self):
        async def scenario() -> dict:
            return await MonitorService(FakeSdkClient()).trend(
                start=date(2026, 12, 1),
                end=date(2026, 12, 3),
            )

        data = asyncio.run(scenario())
        self.assertEqual(len(data["days"]), 3)
        self.assertEqual(data["days"][-1], {
            "date": "2026-12-03",
            "session_count": 0,
            "active_users": 0,
            "user_turns": 0,
            "model_calls": 0,
        })
        self.assertEqual(data["days"][1]["user_turns"], 1)
        self.assertEqual(data["days"][1]["model_calls"], 1)
