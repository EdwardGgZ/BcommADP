#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""BocomADP 容器运行入口：SDK app + 平台管理路由。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_RUNTIME_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _RUNTIME_DIR.parent

os.environ.setdefault("BAGENT_CONFIG_DIR", str(_RUNTIME_DIR / "agent_configs"))
os.chdir(_RUNTIME_DIR)
sys.path.insert(0, str(_PROJECT_ROOT / "src"))
sys.path.insert(0, str(_RUNTIME_DIR))

import uvicorn  # noqa: E402

import micro_config  # noqa: E402,F401
from bocomagent.app.main import create_app  # noqa: E402
from bocomagent.providers import EllmChatModel  # noqa: E402

from bocomadp.bootstrap import assert_agent_factories, ensure_patch_ready  # noqa: E402
import bocomadp.products.agent_tools  # noqa: E402,F401 —— import 即注册 StartupStep
import bocomadp.products.builtin_agents  # noqa: E402,F401 —— 注册内置智能体
from bocomadp.capabilities import router as capabilities_router  # noqa: E402
from bocomadp.products.credentials import router as credentials_router  # noqa: E402
from bocomadp.products.knowledge import router as knowledge_router  # noqa: E402
from bocomadp.products.identity import router as identity_router  # noqa: E402
from bocomadp.products.knowledge_compat import router as knowledge_compat_router  # noqa: E402
from bocomadp.products.market import router as market_router  # noqa: E402
from bocomadp.products.memory_config import router as memory_config_router  # noqa: E402
from bocomadp.products.operations import router as operations_router  # noqa: E402
from bocomadp.products.schedules import router as schedules_router  # noqa: E402
from bocomadp.products.skillhub import router as skillhub_router  # noqa: E402
from bocomadp.products.team import router as team_router  # noqa: E402
from bocomadp.products.tools import router as tools_router  # noqa: E402
from bocomadp.products.tts import router as tts_router  # noqa: E402
from bocomadp.products.usage import router as usage_router  # noqa: E402
from bocomadp.routers.agent import router as platform_agent_router  # noqa: E402
from bocomadp.routers.monitor import router as platform_monitor_router  # noqa: E402
from bocomadp.routers.scenarios import router as platform_scenarios_router  # noqa: E402
from bocomadp.routers.versions import router as platform_versions_router  # noqa: E402

ensure_patch_ready()
app = create_app()
app.include_router(platform_agent_router)
app.include_router(platform_scenarios_router)
app.include_router(platform_versions_router)
app.include_router(platform_monitor_router)

# 平台产品能力门面：默认代理 SDK，可运行时切换后端
app.include_router(capabilities_router)
app.include_router(credentials_router)
app.include_router(knowledge_router)
app.include_router(identity_router)
app.include_router(market_router)
app.include_router(knowledge_compat_router)
app.include_router(memory_config_router)
app.include_router(tools_router)
app.include_router(schedules_router)
app.include_router(operations_router)
app.include_router(skillhub_router)
app.include_router(team_router)
app.include_router(usage_router)
app.include_router(tts_router)


@app.on_event("startup")
def _assert_agent_factories_on_startup() -> None:
    assert_agent_factories()


@app.on_event("startup")
async def _start_product_scheduler() -> None:
    from bocomadp.products.schedules import start_scheduler

    await start_scheduler()

_models_dir = Path("./models")
if _models_dir.is_dir():
    EllmChatModel.set_models_dir(_models_dir)
else:
    print(f"[WARN] 模型卡目录不存在，跳过 set_models_dir: {_models_dir}")


if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8012"))
    uvicorn.run(
        app,
        host=host,
        port=port,
        timeout_graceful_shutdown=int(
            os.environ.get("SHUTDOWN_TIMEOUT_SECS", "10")
        ),
    )
