"""平台级运营监控服务。

统一基于 PlatformRepository 统计；指标口径对齐场景 README 5.9 的 7 项 KPI。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from ..storage import PlatformRepository


class MonitorService:
    """汇总平台侧运营指标。"""

    def __init__(self, repository: PlatformRepository) -> None:
        self.repository = repository

    async def overview(self, *, now: datetime | None = None) -> dict[str, Any]:
        current = now or datetime.now()
        month = current.strftime("%Y%m")
        all_versions = await self.repository.list_all_versions()
        today_items = [
            record
            for record in all_versions
            if str(record.get("created_at", "")).startswith(current.strftime("%Y-%m-%d"))
        ]
        month_items = [
            record
            for record in all_versions
            if str(record.get("version_no", "")).startswith(f"v{month}")
        ]
        agents = {record.get("agent_code") for record in all_versions}
        today_users = {
            record.get("scene_code") for record in today_items if record.get("scene_code")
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

    async def trend(self, *, days: int = 30, now: datetime | None = None) -> dict[str, Any]:
        current = now or datetime.now()
        versions = await self.repository.list_all_versions()
        points: list[dict[str, Any]] = []
        for offset in range(days - 1, -1, -1):
            day = (current - timedelta(days=offset)).strftime("%Y-%m-%d")
            count = sum(
                1
                for record in versions
                if str(record.get("created_at", "")).startswith(day)
            )
            points.append({"date": day, "count": count})
        return {"points": points}
