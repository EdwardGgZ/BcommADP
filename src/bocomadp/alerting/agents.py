"""告警目标智能体解析：从 scope 提取 agent_code，并 best-effort 解析 agent 名称。

智能体真源在 SDK，名称解析是旁路能力：失败/超时只返回空串并记 debug 日志，
绝不影响预警评估与对话主流程。名称按短 TTL 缓存，避免每轮评估重复调用 SDK。
"""

from __future__ import annotations

import dataclasses
import logging
import time

logger = logging.getLogger("bocomadp.alerting.agents")

_CACHE_TTL_SECONDS = 60.0
_NAME_CACHE: dict[str, str] = {}
_CACHE_EXPIRES_AT = 0.0

_NON_AGENT_PREFIXES = (
    "user:",
    "global",
    "orchestration:",
    "debug:",
    "session-slot:",
    "slot:",
)
_OWNER_THROTTLE_SUFFIXES = (":quota", ":capacity")
#: 精确匹配的非智能体 scope（调试池 owner 恰为 ``debug``，不是智能体标识）
_NON_AGENT_SCOPES = frozenset({"global", "debug"})


def agent_code_of(scope: str) -> str:
    """从告警目标 scope 推导 agent_code；非智能体维度返回空串。"""
    text = str(scope or "").strip()
    if not text:
        return ""
    if text.startswith("agent:"):
        rest = text[len("agent:"):]
        # 工具失败 scope 形如 agent:{agent_code}:tool:{tool_name}
        if ":tool:" in rest:
            rest = rest.split(":tool:", 1)[0]
        return rest
    if text in _NON_AGENT_SCOPES or text.startswith(_NON_AGENT_PREFIXES):
        return ""
    # 槽位拒绝 scope 形如 {owner}:quota / {owner}:capacity
    for suffix in _OWNER_THROTTLE_SUFFIXES:
        if text.endswith(suffix):
            owner = text[: -len(suffix)]
            if not owner or owner.startswith(_NON_AGENT_PREFIXES):
                return ""
            return owner
    # 并发水位 scope 直接使用场景 owner（智能体时为裸 agent_code）
    return text


async def _load_agent_names() -> dict[str, str]:
    from ..config import SdkAdapterSettings
    from ..sdk.manage_client import ManageClient
    from ..services.agent_service import AgentService

    settings = SdkAdapterSettings.from_env()
    # 旁路查询限制超时，避免拖慢评估周期
    settings = dataclasses.replace(
        settings, timeout_seconds=min(float(settings.timeout_seconds), 2.0)
    )
    result = await AgentService(ManageClient(settings)).list_agents(limit=1000)
    names: dict[str, str] = {}
    for item in result.get("items") or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("agent_code") or "").strip()
        if code:
            names[code] = str(
                item.get("name") or item.get("agent_name") or ""
            ).strip()
    return names


async def resolve_agent_name(agent_code: str) -> str:
    """查询智能体名称；失败返回空串。"""
    global _CACHE_EXPIRES_AT
    code = str(agent_code or "").strip()
    if not code:
        return ""
    now = time.monotonic()
    if now >= _CACHE_EXPIRES_AT:
        try:
            names = await _load_agent_names()
            _NAME_CACHE.clear()
            _NAME_CACHE.update(names)
        except Exception:  # noqa: BLE001 - 名称解析失败不影响评估
            logger.debug("alerting agents: load names failed", exc_info=True)
        _CACHE_EXPIRES_AT = now + _CACHE_TTL_SECONDS
    return _NAME_CACHE.get(code, "")


def reset_cache() -> None:
    """测试用：清空名称缓存。"""
    global _CACHE_EXPIRES_AT
    _NAME_CACHE.clear()
    _CACHE_EXPIRES_AT = 0.0


__all__ = ["agent_code_of", "reset_cache", "resolve_agent_name"]
