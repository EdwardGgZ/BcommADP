"""BocomADP 平台应用装配入口。"""

from __future__ import annotations

from fastapi import FastAPI

from .bootstrap import disable_openapi_docs
from .capabilities import router as capabilities_router
from .products.credentials import router as credentials_router
from .products.knowledge import router as knowledge_router
from .products.identity import router as identity_router
from .products.market import router as market_router
from .products.operations import router as operations_router
from .products.ops_routing import router as ops_routing_router
from .products.prompt_templates import router as prompt_templates_router
from .products.schedules import router as schedules_router
from .products.skillhub import router as skillhub_router
from .products.system_prompts import router as system_prompts_router
from .products.orchestration import router as orchestration_router
from .products.tools import router as tools_router
from .products.tts import router as tts_router
from .products.usage import router as usage_router
from .products.transfer import router as transfer_router
from .routers.agent import router as agent_router
from .routers.alerts import router as alerts_router
from .routers.monitor import router as monitor_router
from .routers.scenarios import router as scenarios_router
from .routers.versions import router as versions_router


def create_platform_app() -> FastAPI:
    """创建平台管理端应用（独立入口；容器实际走 runtime/main.py）。"""
    app = FastAPI(title="BocomADP Platform")
    disable_openapi_docs(app)
    app.include_router(agent_router)
    app.include_router(scenarios_router)
    app.include_router(versions_router)
    app.include_router(monitor_router)
    app.include_router(alerts_router)
    app.include_router(capabilities_router)
    app.include_router(credentials_router)
    app.include_router(knowledge_router)
    app.include_router(identity_router)
    app.include_router(market_router)
    app.include_router(tools_router)
    app.include_router(schedules_router)
    app.include_router(operations_router)
    app.include_router(ops_routing_router)
    app.include_router(skillhub_router)
    app.include_router(system_prompts_router)
    app.include_router(prompt_templates_router)
    app.include_router(orchestration_router)
    app.include_router(usage_router)
    app.include_router(tts_router)
    app.include_router(transfer_router)
    return app
