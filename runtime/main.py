#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""BocomADP 容器运行入口：SDK app + 平台管理路由。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_RUNTIME_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _RUNTIME_DIR.parent

# Stage 0-pre：运行目录装配必须先于任何 bocomagent import（Settings 单例在首个
# bocomagent.*config import 时构造），否则资产根回落到 whl 包内路径。
os.environ.setdefault("BAGENT_CONFIG_DIR", str(_RUNTIME_DIR / "agent_configs"))
os.chdir(_RUNTIME_DIR)
sys.path.insert(0, str(_PROJECT_ROOT / "src"))
sys.path.insert(0, str(_RUNTIME_DIR))

# ============================================================ Stage 0
# 微应用注册续约（MICROAPP_CONFIG 经 PEP 562 惰性加载，不触发 Settings 单例）。
# 外网与内网均走 bocomagent.microapp，内网发行包补全了定制逻辑；
# 必须先于 Stage 1 的配置加载，且 install_log_bridge 必须在 logger_setup
# （begin_renew_micro_app_ins 内部调用）之后装配。
from bocomagent.microapp import begin_renew_micro_app_ins  # noqa: E402
from bocomagent.common.bizlog.log_polish import install_log_polish  # noqa: E402
from bocomagent.common.bizlog.log_bridge import install_log_bridge  # noqa: E402
from micro_config import MICROAPP_CONFIG  # noqa: E402

install_log_polish()
# 微应用注册中心仅内网可达；本地/无内网环境通过部署参数关闭，避免续约线程刷错误日志。
_microapp_registration = os.environ.get(
    "MICROAPP_REGISTRATION_ENABLED", "true"
).strip().lower() not in {"0", "false", "no", "off"}
if _microapp_registration:
    begin_renew_micro_app_ins(MICROAPP_CONFIG)
install_log_bridge()

# ============================================================ Stage 1
# 注册 app_env（AppEnvSource）并构造 Settings 单例，不写 os.environ。
from micro_config import APP_CONFIG  # noqa: E402

import uvicorn  # noqa: E402
from bocomagent.app.main import create_app  # noqa: E402
from bocomagent.providers import EllmChatModel  # noqa: E402

from bocomadp.bootstrap import (  # noqa: E402
    assert_agent_factories,
    disable_openapi_docs,
    ensure_patch_ready,
)
import bocomadp.adapters.bocomagent.startup  # noqa: E402,F401 —— 注册平台 StartupStep
from bocomadp.capabilities import router as capabilities_router  # noqa: E402
from bocomadp.products.credentials import router as credentials_router  # noqa: E402
from bocomadp.products.cross_search import router as cross_search_router  # noqa: E402
from bocomadp.products.knowledge import router as knowledge_router  # noqa: E402
from bocomadp.products.identity import router as identity_router  # noqa: E402
from bocomadp.products.market import router as market_router  # noqa: E402
from bocomadp.products.operations import router as operations_router  # noqa: E402
from bocomadp.products.ops_routing import router as ops_routing_router  # noqa: E402
from bocomadp.products.schedules import router as schedules_router  # noqa: E402
from bocomadp.products.skillhub import router as skillhub_router  # noqa: E402
from bocomadp.products.system_prompts import router as system_prompts_router  # noqa: E402
from bocomadp.products.prompt_templates import router as prompt_templates_router  # noqa: E402
from bocomadp.products.orchestration import router as orchestration_router  # noqa: E402
from bocomadp.products.tools import router as tools_router  # noqa: E402
from bocomadp.products.tts import router as tts_router  # noqa: E402
from bocomadp.products.usage import router as usage_router  # noqa: E402
from bocomadp.products.transfer import router as transfer_router  # noqa: E402
from bocomadp.products.tool_access import router as tool_access_router  # noqa: E402
from bocomadp.routers.agent import router as platform_agent_router  # noqa: E402
from bocomadp.routers.alerts import router as platform_alerts_router  # noqa: E402
from bocomadp.routers.monitor import router as platform_monitor_router  # noqa: E402
from bocomadp.routers.scenarios import router as platform_scenarios_router  # noqa: E402
from bocomadp.routers.versions import router as platform_versions_router  # noqa: E402

ensure_patch_ready()
from bocomadp.adapters.bocomagent.workspace.workspace_k8s import (  # noqa: E402
    install_k8s_workspace_support,
)

install_k8s_workspace_support()
app = create_app()
disable_openapi_docs(app)
from bocomadp.adapters.bocomagent.concurrency.chat_concurrency_guard import (  # noqa: E402
    install_chat_concurrency_guard,
)

install_chat_concurrency_guard(app)
app.include_router(platform_agent_router)
app.include_router(platform_scenarios_router)
app.include_router(platform_versions_router)
app.include_router(platform_monitor_router)
app.include_router(platform_alerts_router)

# 平台产品能力门面：默认代理 SDK，可运行时切换后端
app.include_router(capabilities_router)
app.include_router(credentials_router)
app.include_router(cross_search_router)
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
app.include_router(tool_access_router)


# 模型卡目录取自聚合根（app_env 经 AppEnvSource 生效，不写 os.environ）
_models_dir = Path(str(APP_CONFIG.MODELS_DIR or "./models"))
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
        # log_config=None：避免 uvicorn 默认 dictConfig 重挂 handler，反杀
        # install_log_bridge 的单通道收口（对齐 1.3.5 starter 契约）。
        log_config=None,
        timeout_graceful_shutdown=int(
            os.environ.get("SHUTDOWN_TIMEOUT_SECS", "10")
        ),
    )
