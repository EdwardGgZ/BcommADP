"""平台统一监控路由：运营 KPI 与趋势。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from ..api import envelope
from ..scenarios import SceneRegistry
from ..services.monitor_service import MonitorService
from ..versions import VersionStore

router = APIRouter(prefix="/platform/monitor", tags=["platform-monitor"])

DEFAULT_VERSION_STORE = VersionStore()
DEFAULT_SCENE_REGISTRY = SceneRegistry()
DEFAULT_SERVICE = MonitorService(DEFAULT_VERSION_STORE, DEFAULT_SCENE_REGISTRY)


@router.get("/overview")
async def overview() -> dict:
    return envelope(DEFAULT_SERVICE.overview())


@router.get("/trend")
async def trend(days: int = Query(default=30, ge=1, le=365)) -> dict:
    return envelope(DEFAULT_SERVICE.trend(days=days))
