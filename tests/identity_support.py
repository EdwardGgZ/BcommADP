"""测试用 GUWP 认证模拟中间件。

生产环境由 SDK AuthMiddleware 用 guwpToken 调 GUWP 解析身份并写入
``request.state.user``；测试 app 是独立的 FastAPI 实例，没有该中间件，
这里用 ``X-User-ID`` 请求头模拟“已通过认证的主体”，让测试走与生产
相同的平台授权代码路径。
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote

os.environ.setdefault("BOCOMADP_BOOTSTRAP_ADMIN", "admin")


class TestIdentityMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") in ("http", "websocket"):
            headers = {
                key.decode("latin-1").lower(): value.decode("latin-1")
                for key, value in scope.get("headers", [])
            }
            raw = headers.get("x-user-id") or headers.get("usercode") or ""
            user_id = unquote(raw).strip()
            if user_id:
                scope.setdefault("state", {})["user"] = SimpleNamespace(
                    user_id=user_id, login_name=user_id
                )
        await self.app(scope, receive, send)


def install_test_identity(app: Any) -> Any:
    """给测试 FastAPI 应用挂上可信身份注入中间件。"""
    app.add_middleware(TestIdentityMiddleware)
    return app
