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

from bocomadp.routers.agent import router as platform_agent_router  # noqa: E402
from bocomadp.routers.scenarios import router as platform_scenarios_router  # noqa: E402

app = create_app()
app.include_router(platform_agent_router)
app.include_router(platform_scenarios_router)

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
