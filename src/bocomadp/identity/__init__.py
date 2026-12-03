"""智能体身份域：平台 agent_code 与 SDK agent_id 解耦。"""

from .models import (
    AGENT_CODE_PATTERN,
    SDK_AGENT_ID_PATTERN,
    AgentIdentity,
    InvalidAgentCodeError,
    InvalidSdkAgentIdError,
    parse_sdk_identity,
    validate_agent_code,
    validate_sdk_agent_id,
)

__all__ = [
    "AGENT_CODE_PATTERN",
    "SDK_AGENT_ID_PATTERN",
    "AgentIdentity",
    "InvalidAgentCodeError",
    "InvalidSdkAgentIdError",
    "parse_sdk_identity",
    "validate_agent_code",
    "validate_sdk_agent_id",
]
