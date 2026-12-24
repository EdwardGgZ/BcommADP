"""智能体级知识库选库配置（平台写 SDK 配置块，SDK 负责装配检索工具）。

职责边界：
- 平台：知识空间目录查询（见 ``knowledge.py``）与选库配置接口；
  把用户勾选的空间与检索参数写入 SDK ``agent_config.config_json.knowledge``，
  由 SDK ``KnowledgeAgentPolicy`` 校验并作为结构真源。
- SDK：database 模式下 ``config_json.knowledge`` 经 manage 写库热更
  ``sync_from_snapshot``，请求期 ``build_knowledge_tools`` 按策略装配
  ``cross_search`` 工具，业务参数闭包冻结、模型只传 ``keyword``；
  全局兜底参数取 ``KNOWLEDGE_PARAMS``，检索地址取 ``KNOWLEDGE_API_BASE_URL``。

平台不再持有独立的选库表、引用空间表或自研检索工具，避免与 SDK 装配重复。
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..adapters.bocomagent import get_agent_config_policy
from ..ids import normalize_agent_code
from ..services.agent_service import AgentService, AgentServiceError
from ..sdk.manage_client import ManageClientError
from .identity import current_user, platform_router
from .ownership import OwnershipError, agent_owner, require_agent_owner

logger = logging.getLogger("bocomadp.cross_search")

router = platform_router(prefix="/api/agents", tags=["platform-cross-search"])


class KnowledgeConfigPayload(BaseModel):
    """智能体级知识检索配置，字段与 SDK ``KnowledgeAgentPolicy`` 一致。"""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    user_code: str = ""
    search_type: str = "0"
    space_codes: list[str] = Field(default_factory=list)
    text_top_n: int | None = Field(default=None, ge=1)
    vector_top_n: int | None = Field(default=None, ge=1)

    @field_validator("search_type")
    @classmethod
    def _check_search_type(cls, value: str) -> str:
        text = str(value or "0").strip() or "0"
        if text not in ("0", "1", "2"):
            raise ValueError("search_type 仅支持 0/1/2")
        return text

    @field_validator("space_codes", mode="before")
    @classmethod
    def _coerce_list(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, (list, tuple)):
            raise ValueError("space_codes 必须是字符串数组")
        return [str(item).strip() for item in value if str(item or "").strip()]


def _agent_service() -> AgentService:
    from ..config import SdkAdapterSettings
    from ..sdk.manage_client import ManageClient

    return AgentService(ManageClient(SdkAdapterSettings.from_env()))


def _sdk_knowledge_block(config: dict[str, Any]) -> dict[str, Any]:
    """按 SDK 策略模型校验并归一化 knowledge 配置块。"""
    try:
        return get_agent_config_policy().validate(
            {"knowledge": config}, agent_code=""
        )["knowledge"]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _require_agent(
    agent_code: str, request: Request
) -> tuple[str, str]:
    operator = current_user(request)
    try:
        agent = await require_agent_owner(
            _agent_service(), agent_code, operator
        )
    except OwnershipError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except (ManageClientError, AgentServiceError) as exc:
        detail = getattr(exc, "detail", str(exc))
        raise HTTPException(status_code=502, detail=detail) from exc
    return operator, agent_owner(agent) or operator


def _knowledge_from_profile(profile: dict[str, Any]) -> dict[str, Any] | None:
    config = profile.get("config") or profile.get("config_json") or {}
    if not isinstance(config, dict):
        return None
    block = config.get("knowledge")
    if not isinstance(block, dict) or not block.get("enabled"):
        return None
    return block


async def _load_knowledge(code: str) -> dict[str, Any] | None:
    profile = await _agent_service().get_profile(code)
    return _knowledge_from_profile(profile)


async def _save_knowledge(code: str, config: dict[str, Any]) -> None:
    """写 SDK config.knowledge 块；SDK 写库后自动刷新运行态策略快照。"""
    block = _sdk_knowledge_block(config)
    await _agent_service().update_profile(code, {"config": {"knowledge": block}})


async def _record_version(agent_code: str) -> None:
    try:
        from ..versions.service import record_agent_version

        await record_agent_version(normalize_agent_code(agent_code))
    except Exception:  # noqa: BLE001 - 版本补记失败不阻断配置保存
        logger.warning("记录智能体版本失败 agent=%s", agent_code, exc_info=True)


@router.get("/{agent_code}/cross-search-config")
async def get_agent_cross_search_config(
    agent_code: str, request: Request
) -> dict[str, Any]:
    await _require_agent(agent_code, request)
    code = normalize_agent_code(agent_code)
    config = await _load_knowledge(code)
    if config is None:
        return {"agent_code": code, "configured": False, "config": None}
    return {"agent_code": code, "configured": True, "config": config}


@router.put("/{agent_code}/cross-search-config")
async def set_agent_cross_search_config(
    agent_code: str, body: KnowledgeConfigPayload, request: Request
) -> dict[str, Any]:
    await _require_agent(agent_code, request)
    code = normalize_agent_code(agent_code)
    config = body.model_dump()
    await _save_knowledge(code, config)
    await _record_version(code)
    return {"agent_code": code, "configured": True, "config": config}


@router.delete("/{agent_code}/cross-search-config")
async def reset_agent_cross_search_config(
    agent_code: str, request: Request
) -> dict[str, Any]:
    await _require_agent(agent_code, request)
    code = normalize_agent_code(agent_code)
    await _save_knowledge(code, {"enabled": False, "space_codes": []})
    await _record_version(code)
    return {"agent_code": code, "configured": False}


__all__ = ["KnowledgeConfigPayload", "router"]
