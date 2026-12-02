"""平台监控服务单元测试。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from bocomadp.api import envelope
from bocomadp.scenarios import SceneRegistry
from bocomadp.services.monitor_service import MonitorService
from bocomadp.versions import VersionStore


class EnvelopeTests(TestCase):
    def test_success_envelope(self):
        self.assertEqual(
            envelope({"a": 1}),
            {"code": 0, "message": "ok", "data": {"a": 1}},
        )


class MonitorServiceTests(TestCase):
    def test_overview_kpi_keys(self):
        with TemporaryDirectory() as tmp:
            store = VersionStore(Path(tmp) / "versions.json")
            registry = SceneRegistry(Path(tmp) / "scenes.json")
            store.add("agent-1", {}, scene_code="deep_research", now=datetime(2026, 12, 2))
            service = MonitorService(store, registry)
            data = service.overview(now=datetime(2026, 12, 2))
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
        with TemporaryDirectory() as tmp:
            service = MonitorService(
                VersionStore(Path(tmp) / "versions.json"),
                SceneRegistry(Path(tmp) / "scenes.json"),
            )
            data = service.trend(days=3, now=datetime(2026, 12, 2))
            self.assertEqual(len(data["points"]), 3)
            self.assertEqual(data["points"][-1]["date"], "2026-12-02")
