"""平台 agent_id 与 SDK agent_code 的映射。"""

from __future__ import annotations

import re

_AGENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


class InvalidAgentIdError(ValueError):
    """平台 agent_id 不合法。"""


def normalize_agent_id(value: object) -> str:
    """校验并返回平台对外使用的 agent_id。"""
    if not isinstance(value, str):
        raise InvalidAgentIdError("agent_id must be a string")
    agent_id = value.strip()
    if not _AGENT_ID_PATTERN.fullmatch(agent_id):
        raise InvalidAgentIdError(f"invalid agent_id: {value!r}")
    return agent_id


def to_agent_code(agent_id: str) -> str:
    """平台 agent_id 到 SDK agent_code；当前取值一致。"""
    return normalize_agent_id(agent_id)


def from_agent_code(agent_code: str) -> str:
    """SDK agent_code 到平台 agent_id；当前取值一致。"""
    return normalize_agent_id(agent_code)
