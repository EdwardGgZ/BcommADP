"""请求级自定义参数兼容层：读取 SDK 会话参数中的 custom_params。"""
from __future__ import annotations

import json
from typing import Any


def get_custom_params() -> dict[str, Any]:
    """返回当前会话的请求级参数；未透传时返回空字典。"""
    try:
        from ...adapters.bocomagent import get_session_context

        raw = get_session_context().params().get("custom_params")
    except Exception:
        return {}
    if not raw:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    try:
        value = json.loads(str(raw))
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}
