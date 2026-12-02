"""BocomADP 平台应用装配入口。"""

from __future__ import annotations

from fastapi import FastAPI

from .routers.agent import router as agent_router
from .routers.monitor import router as monitor_router
from .routers.scenarios import router as scenarios_router
from .routers.versions import router as versions_router


def create_platform_app() -> FastAPI:
    """创建平台管理端应用。"""
    app = FastAPI(title="BocomADP Platform")
    app.include_router(agent_router)
    app.include_router(scenarios_router)
    app.include_router(versions_router)
    app.include_router(monitor_router)
    return app
