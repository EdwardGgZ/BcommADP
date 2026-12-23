"""认证上下文兼容层：从 SDK 会话参数读取 guwpToken 等凭据并注入请求头。

原平台在 deerflow 路由层解析 custom_params 后写入 ContextVar；当前 SDK 在
gateway 入口已解析 guwpToken，平台通过 ContextProvider 把令牌写入会话参数，
工具执行时按原优先级还原认证头。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class ResolvedAuth:
    auth_mode: Literal[
        "guwp-token", "jrt-auth-code", "okic-token", "guip-token",
        "muwp-user", "guip-user", "none",
    ] = "none"
    guwp_token: str = ""
    jrt_auth_code: str = ""
    okic_token: str = ""
    okic_type: str = ""
    guip_token: str = ""
    muwp_user: dict[str, Any] = field(default_factory=dict)
    guip_user: dict[str, Any] = field(default_factory=dict)


def _session_params() -> dict[str, str]:
    try:
        from ...adapters.bocomagent import get_session_context

        return get_session_context().params() or {}
    except Exception:
        return {}


def get_resolved_auth() -> ResolvedAuth:
    params = _session_params()
    # 兼容会话参数里直接放 JSON 的 muwp_user/guip_user
    import json
    def _dict(key: str) -> dict[str, Any]:
        raw = params.get(key)
        if isinstance(raw, dict):
            return raw
        if not raw:
            return {}
        try:
            value = json.loads(str(raw))
        except (ValueError, TypeError):
            return {}
        return value if isinstance(value, dict) else {}

    guwp_token = str(params.get("guwp_token") or params.get("guwptoken") or "")
    jrt_auth_code = str(params.get("jrt_auth_code") or "")
    okic_token = str(params.get("okic_token") or "")
    okic_type = str(params.get("okic_type") or "")
    guip_token = str(params.get("guip_token") or "")
    muwp_user = _dict("muwp_user")
    guip_user = _dict("guip_user")
    if guwp_token:
        return ResolvedAuth(auth_mode="guwp-token", guwp_token=guwp_token)
    if jrt_auth_code:
        return ResolvedAuth(auth_mode="jrt-auth-code", jrt_auth_code=jrt_auth_code)
    if okic_token:
        return ResolvedAuth(
            auth_mode="okic-token", okic_token=okic_token, okic_type=okic_type
        )
    if guip_token:
        return ResolvedAuth(auth_mode="guip-token", guip_token=guip_token)
    if muwp_user:
        return ResolvedAuth(auth_mode="muwp-user", muwp_user=muwp_user)
    if guip_user:
        return ResolvedAuth(auth_mode="guip-user", guip_user=guip_user)
    return ResolvedAuth(auth_mode="none")


def build_auth_headers(headers: dict[str, str]) -> dict[str, str]:
    auth = get_resolved_auth()
    if auth.auth_mode == "guwp-token" and auth.guwp_token:
        headers["guwp-token"] = auth.guwp_token
    elif auth.auth_mode == "jrt-auth-code" and auth.jrt_auth_code:
        headers["jrt-auth-code"] = auth.jrt_auth_code
    elif auth.auth_mode == "okic-token" and auth.okic_token:
        headers["okic-token"] = auth.okic_token
        headers["okic-type"] = auth.okic_type
    elif auth.auth_mode == "guip-token" and auth.guip_token:
        headers["guip-token"] = auth.guip_token
    return headers


def attach_user_identity(body: dict[str, Any]) -> dict[str, Any]:
    auth = get_resolved_auth()
    if auth.auth_mode == "muwp-user" and auth.muwp_user:
        body.setdefault("REQ_BODY", {})["muwpUser"] = auth.muwp_user
    elif auth.auth_mode == "guip-user" and auth.guip_user:
        body.setdefault("REQ_BODY", {})["guipUser"] = auth.guip_user
    return body


def attach_muwp_user(body: dict[str, Any]) -> dict[str, Any]:
    return attach_user_identity(body)


def ensure_auth_initialized() -> None:
    """占位：当前上下文按需读取会话参数，无需显式初始化。"""
    return None
