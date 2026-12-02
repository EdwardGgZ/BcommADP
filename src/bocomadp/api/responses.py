"""统一响应封装与错误码。

响应格式：{code, message, data}，code=0 表示成功。
"""

from __future__ import annotations

from typing import Any


class ApiError(Exception):
    """带业务错误码的异常。"""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def envelope(data: Any, *, message: str = "ok") -> dict[str, Any]:
    """成功响应。"""
    return {"code": 0, "message": message, "data": data}


def error_payload(code: str, message: str) -> dict[str, Any]:
    """错误响应体。"""
    return {"code": code, "message": message, "data": None}
