"""智能体身份模型。

平台对外统一使用 ``agent_code``（与 SDK 同名同义，创建后不可变）。
SDK 后端生成的 32 位标识单独持久化为 ``sdk_agent_id``，仅用于跨平台导入导出身份判定。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

# 允许 SDK 内置 agent_code 以 `_` 开头（如 `_agent-creator`）。
AGENT_CODE_PATTERN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,99}$")
SDK_AGENT_ID_PATTERN = re.compile(r"^\d{14}[0-9a-f]{18}$")


class InvalidAgentCodeError(ValueError):
    """平台 agent_code 不合法。"""


class InvalidSdkAgentIdError(ValueError):
    """SDK 32 位标识不合法。"""


def validate_agent_code(value: object) -> str:
    """校验并返回平台对外的 agent_code。"""
    if not isinstance(value, str):
        raise InvalidAgentCodeError("agent_code must be a string")
    code = value.strip()
    if not AGENT_CODE_PATTERN.fullmatch(code):
        raise InvalidAgentCodeError(f"invalid agent_code: {value!r}")
    return code


def validate_sdk_agent_id(value: object) -> str:
    """校验 SDK 生成的 32 位标识。"""
    if not isinstance(value, str):
        raise InvalidSdkAgentIdError("sdk_agent_id must be a string")
    sdk_agent_id = value.strip()
    if not SDK_AGENT_ID_PATTERN.fullmatch(sdk_agent_id):
        raise InvalidSdkAgentIdError(f"invalid sdk_agent_id: {value!r}")
    return sdk_agent_id


def utc_now_iso() -> str:
    """返回秒精度的 UTC 时间字符串。"""
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def parse_sdk_identity(
    created: Any, fallback_code: str
) -> tuple[str, str | None]:
    """从 SDK 创建/详情响应提取 agent_code 与 SDK 32 位标识。

    SDK 响应形如 ``{"resource": ..., "item": {...}}``，item 为驼峰键；
    ``agentId`` 是 SDK 内部 32 位标识，与平台 ``agent_code`` 是两个字段，
    绝不可互相顶替。
    """
    item = created.get("item") if isinstance(created, dict) else None
    item = (
        item
        if isinstance(item, dict)
        else (created if isinstance(created, dict) else {})
    )
    code = str(
        item.get("agentCode") or item.get("agent_code") or fallback_code
    ).strip()
    sdk_id = item.get("agentId")
    sdk_id_value: str | None = None
    if isinstance(sdk_id, str) and sdk_id.strip():
        try:
            sdk_id_value = validate_sdk_agent_id(sdk_id)
        except InvalidSdkAgentIdError:
            sdk_id_value = None
    return validate_agent_code(code), sdk_id_value


@dataclass(frozen=True)
class AgentIdentity:
    """平台 agent_code 到 SDK 身份的持久化映射。"""

    agent_code: str
    sdk_agent_id: str
    name: str
    created_at: str
    updated_at: str

    @classmethod
    def create(
        cls, agent_code: str, sdk_agent_id: str, name: str
    ) -> "AgentIdentity":
        now = utc_now_iso()
        return cls(
            agent_code=validate_agent_code(agent_code),
            sdk_agent_id=validate_sdk_agent_id(sdk_agent_id),
            name=name.strip(),
            created_at=now,
            updated_at=now,
        )

    def to_record(self) -> dict[str, Any]:
        return {
            "agent_code": self.agent_code,
            "sdk_agent_id": self.sdk_agent_id,
            "name": self.name,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_record(cls, data: dict[str, Any]) -> "AgentIdentity":
        return cls(
            agent_code=validate_agent_code(data.get("agent_code")),
            sdk_agent_id=validate_sdk_agent_id(data.get("sdk_agent_id")),
            name=str(data.get("name") or ""),
            created_at=str(data.get("created_at") or utc_now_iso()),
            updated_at=str(data.get("updated_at") or utc_now_iso()),
        )
