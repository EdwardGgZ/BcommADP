"""平台 agent_code 与 SDK 标识映射。

平台对外统一使用 ``agent_code``（与 SDK 同名同义，创建后不可变）。
历史 API 名 ``agent_id`` / ``normalize_agent_id`` 保留为兼容别名，
语义已收敛为「平台 agent_code」，不再指代 SDK 的 32 位 agent_id。
SDK 的 32 位 agent_id 由 :mod:`bocomadp.identity` 单独持久化。
"""

from __future__ import annotations

from .identity.models import (
    InvalidAgentCodeError,
    InvalidSdkAgentIdError,
    validate_agent_code,
    validate_sdk_agent_id,
)

InvalidAgentIdError = InvalidAgentCodeError

normalize_agent_code = validate_agent_code
normalize_agent_id = validate_agent_code


def to_agent_code(agent_code: str) -> str:
    """平台 agent_code 到 SDK agent_code；同名同义。"""
    return validate_agent_code(agent_code)


def from_agent_code(agent_code: str) -> str:
    """SDK agent_code 到平台 agent_code；同名同义。"""
    return validate_agent_code(agent_code)


__all__ = [
    "InvalidAgentCodeError",
    "InvalidAgentIdError",
    "InvalidSdkAgentIdError",
    "from_agent_code",
    "normalize_agent_code",
    "normalize_agent_id",
    "to_agent_code",
    "validate_agent_code",
    "validate_sdk_agent_id",
]
