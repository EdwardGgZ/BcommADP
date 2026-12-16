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

#: 平台内置智能体：由平台配置供给，只服务智能工作台，不进入用户可见的
#: 开发列表与市场，也不参与发布审批。
AGENT_CREATOR_CODE = "_agent-creator"
BUILTIN_AGENT_CODES: frozenset[str] = frozenset({AGENT_CREATOR_CODE})


def is_builtin_agent(agent_code: str | None) -> bool:
    """判断是否为平台内置智能体。

    入参是平台规范字段 ``agent_code`` 的值，调用方须先完成 SDK→平台契约
    转换；本函数不猜测字段名，避免同一概念的多形态兜底。
    """
    return str(agent_code or "").strip() in BUILTIN_AGENT_CODES


__all__ = [
    "AGENT_CREATOR_CODE",
    "BUILTIN_AGENT_CODES",
    "InvalidAgentCodeError",
    "InvalidSdkAgentIdError",
    "from_agent_code",
    "is_builtin_agent",
    "normalize_agent_code",
    "to_agent_code",
    "validate_agent_code",
    "validate_sdk_agent_id",
]
