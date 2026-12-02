"""平台统一监控路由：运营 KPI 与趋势。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from ..api import envelope
from ..config import PlatformSettings
from ..services.monitor_service import MonitorService
from ..storage import new_repository

router = APIRouter(prefix="/platform/monitor", tags=["platform-monitor"])


def _service() -> MonitorService:
    settings = PlatformSettings.from_env()
    return MonitorService(new_repository(settings.storage_backend))


@router.get("/overview")
async def overview() -> dict:
    return envelope(await _service().overview())


@router.get("/trend")
async def trend(days: int = Query(default=30, ge=1, le=365)) -> dict:
    return envelope(await _service().trend(days=days))
