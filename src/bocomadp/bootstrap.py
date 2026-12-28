"""平台入口共享自检。

框架的 ``create_app()`` 内部已按铁律调用 ``patch_toolkit()``，且在 lifespan
启动步骤中注册 AgentFactory。因此：
- ``ensure_patch_ready()`` 在 import 阶段调用，保证兼容层先于业务代码加载；
- ``assert_agent_factories()`` 在应用启动后（或自定义装配完成）调用，断言工厂非空。

两处都通过 ``BootstrapPort`` 调用，不直接依赖 SDK 内部模块。
所有入口复用本模块，避免内联重复逻辑。
"""

from __future__ import annotations

import logging

from .adapters.bocomagent import get_bootstrap

logger = logging.getLogger("bocomadp.bootstrap")


def ensure_patch_ready() -> None:
    """确保框架兼容层已加载。失败时抛 RuntimeError。"""
    try:
        get_bootstrap().patch_toolkit()
    except ImportError as exc:  # pragma: no cover - 运行环境才会触发
        raise RuntimeError("bocomagent SDK 未安装；请先安装最新 bocomagent") from exc


def assert_agent_factories() -> int:
    """断言 Agent 工厂已注册，返回工厂数量。失败时抛 RuntimeError。"""
    try:
        count = get_bootstrap().agent_factory_count()
    except ImportError as exc:  # pragma: no cover - 取决于 SDK 版本
        raise RuntimeError("bocomagent AgentPool 不可用，无法完成装配自检") from exc

    if count <= 0:
        raise RuntimeError("agent_factories 为空：SDK 装配自检失败")
    logger.info("SDK 自检通过：agent_factories=%d", count)
    return count


def disable_openapi_docs(app: object) -> None:
    """禁用 FastAPI 自动生成的 OpenAPI / Swagger / ReDoc 文档端点。

    SDK 的 ``create_app()`` 未关闭文档，且 ``AuthMiddleware`` 将 ``/docs``、
    ``/openapi.json``、``/redoc`` 列入免认证白名单，未授权访问会泄露全部接口定义。
    按迁移红线不改 whl，因此在平台入口装配阶段移除文档路由并关闭 schema 生成。
    """
    doc_route_names = {
        "openapi",
        "swagger_ui_html",
        "swagger_ui_redirect",
        "redoc_html",
    }
    doc_path_suffixes = (
        "/openapi.json",
        "/docs",
        "/docs/oauth2-redirect",
        "/redoc",
    )

    def _is_doc_route(route: object) -> bool:
        if getattr(route, "name", None) in doc_route_names:
            return True
        path = getattr(route, "path", None)
        return isinstance(path, str) and path.endswith(doc_path_suffixes)

    app.routes[:] = [  # type: ignore[attr-defined]
        route
        for route in app.routes  # type: ignore[attr-defined]
        if not _is_doc_route(route)
    ]
    app.openapi_url = None  # type: ignore[attr-defined]
    app.docs_url = None  # type: ignore[attr-defined]
    app.redoc_url = None  # type: ignore[attr-defined]
    logger.info("已关闭 OpenAPI / Swagger / ReDoc 文档端点")


