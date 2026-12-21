"""平台统一监控路由：运营 KPI 与趋势。"""

from __future__ import annotations

from datetime import date

from fastapi import Query, Request

from ..api import envelope
from ..config import SdkAdapterSettings
from ..products.identity import platform_router
from ..products.ownership import visible_owner_for_request
from ..sdk.manage_client import ManageClient
from ..services.monitor_service import MonitorService

router = platform_router(prefix="/platform/monitor", tags=["platform-monitor"])


def _service() -> MonitorService:
    return MonitorService(ManageClient(SdkAdapterSettings.from_env()))


@router.get("/overview")
async def overview(
    request: Request,
    start: date | None = Query(default=None),
    end: date | None = Query(default=None),
    agent_code: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
) -> dict:
    owner = await visible_owner_for_request(request)
    return envelope(
        await _service().overview(
            start=start,
            end=end,
            agent_code=agent_code,
            days=days,
            owner=owner,
        )
    )


@router.get("/trend")
async def trend(
    request: Request,
    start: date | None = Query(default=None),
    end: date | None = Query(default=None),
    agent_code: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
) -> dict:
    owner = await visible_owner_for_request(request)
    return envelope(
        await _service().trend(
            start=start,
            end=end,
            agent_code=agent_code,
            days=days,
            owner=owner,
        )
    )
