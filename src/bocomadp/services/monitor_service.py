"""平台级运营监控服务。

当前基于本地版本与场景绑定统计；生产可接入业务库。
指标口径对齐场景 README 5.9 的 7 项 KPI。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ..scenarios import SceneRegistry
from ..versions import VersionStore


class MonitorService:
    """汇总平台侧运营指标。"""

    def __init__(
        self, version_store: VersionStore, scene_registry: SceneRegistry
    ) -> None:
        self.versions = version_store
        self.scenes = scene_registry

    def overview(self, *, now: datetime | None = None) -> dict[str, Any]:
        current = now or datetime.now()
        today = current.strftime("%Y%m%d")
        month = current.strftime("%Y%m")

        all_versions = [
            record
            for records in self.versions.list_all()
            for record in records
        ]
        today_items = [
            r for r in all_versions if str(r.get("created_at", "")).startswith(current.strftime("%Y-%m-%d"))
        ]
        month_items = [
            r for r in all_versions if str(r.get("version_no", "")).startswith(f"v{month}")
        ]
        agents = {r.get("agent_id") for r in all_versions}
        today_users = {
            r.get("scene_code") for r in today_items if r.get("scene_code")
        }

        return {
            "totalReports": len(all_versions),
            "todayReports": len(today_items),
            "monthReports": len(month_items),
            "avgDurationSec": 0,
            "avgTokens": 0,
            "monthlyActiveUsers": len(agents),
            "dailyActiveUsers": len(today_users),
        }

    def trend(self, *, days: int = 30, now: datetime | None = None) -> dict[str, Any]:
        current = now or datetime.now()
        points: list[dict[str, Any]] = []
        for offset in range(days - 1, -1, -1):
            day = current - timedelta(days=offset)
            points.append({"date": day.strftime("%Y-%m-%d"), "count": 0})
        return {"points": points}
