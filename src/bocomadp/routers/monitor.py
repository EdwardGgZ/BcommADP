"""平台统一监控路由：运营 KPI 与趋势。"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Query

from ..api import envelope
from ..config import SdkAdapterSettings
from ..sdk.manage_client import ManageClient
from ..services.monitor_service import MonitorService

router = APIRouter(prefix="/platform/monitor", tags=["platform-monitor"])


def _service() -> MonitorService:
    return MonitorService(ManageClient(SdkAdapterSettings.from_env()))


@router.get("/overview")
async def overview(
    start: date | None = Query(default=None),
    end: date | None = Query(default=None),
    agent_code: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
) -> dict:
    return envelope(
        await _service().overview(
            start=start, end=end, agent_code=agent_code, days=days
        )
    )


@router.get("/trend")
async def trend(
    start: date | None = Query(default=None),
    end: date | None = Query(default=None),
    agent_code: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
) -> dict:
    return envelope(
        await _service().trend(
            start=start, end=end, agent_code=agent_code, days=days
        )
    )
