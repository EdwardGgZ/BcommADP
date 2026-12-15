"""平台与 SDK 共享的 agent_code 身份契约。

平台对外和 SDK manage API 使用同一个 ``agent_code``，创建后不可变。
SDK 后端生成的 32 位标识统一命名为 ``sdk_agent_id``，由身份域单独持久化，
不参与平台对外契约。
"""

from __future__ import annotations

from .identity.models import (
    InvalidAgentCodeError,
    InvalidSdkAgentIdError,
    validate_agent_code,
    validate_sdk_agent_id,
)

normalize_agent_code = validate_agent_code
to_agent_code = validate_agent_code
from_agent_code = validate_agent_code

__all__ = [
    "InvalidAgentCodeError",
    "InvalidSdkAgentIdError",
    "from_agent_code",
    "normalize_agent_code",
    "to_agent_code",
    "validate_agent_code",
    "validate_sdk_agent_id",
]
