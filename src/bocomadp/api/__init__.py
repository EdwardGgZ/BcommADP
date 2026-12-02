"""平台 API 通用契约：统一响应与错误码。"""

from .responses import ApiError, envelope, error_payload

__all__ = ["ApiError", "envelope", "error_payload"]
