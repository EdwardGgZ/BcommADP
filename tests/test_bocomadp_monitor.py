"""平台监控服务单元测试。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from unittest import TestCase

from bocomadp.api import envelope
from bocomadp.services.monitor_service import MonitorService
from bocomadp.storage import InMemoryRepository


class EnvelopeTests(TestCase):
    def test_success_envelope(self):
        self.assertEqual(
            envelope({"a": 1}),
            {"code": 0, "message": "ok", "data": {"a": 1}},
        )


class MonitorServiceTests(TestCase):
    def test_overview_kpi_keys(self):
        async def scenario() -> dict:
            repository = InMemoryRepository()
            await repository.add_version(
                "agent-1",
                "v20261202.1",
                "deep_research",
                {},
                now=datetime(2026, 12, 2),
            )
            return await MonitorService(repository).overview(
                now=datetime(2026, 12, 2)
            )

        data = asyncio.run(scenario())
        for key in (
            "totalReports",
            "todayReports",
            "monthReports",
            "avgDurationSec",
            "avgTokens",
            "monthlyActiveUsers",
            "dailyActiveUsers",
        ):
            self.assertIn(key, data)
        self.assertEqual(data["todayReports"], 1)

    def test_trend_points(self):
        async def scenario() -> dict:
            return await MonitorService(InMemoryRepository()).trend(
                days=3, now=datetime(2026, 12, 2)
            )

        data = asyncio.run(scenario())
        self.assertEqual(len(data["points"]), 3)
        self.assertEqual(data["points"][-1]["date"], "2026-12-02")
