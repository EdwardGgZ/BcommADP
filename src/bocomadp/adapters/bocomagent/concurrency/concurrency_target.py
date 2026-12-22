"""并发配置目标与键约定。

平台并发限制按「运行目标」统一建模，一次会话请求对应一个目标：

- ``agent``：智能体代码 ``agent_code``；
- ``orchestration``：编排标识 ``intent_type``。

一个编排在会话内执行，所有参与子智能体共享编排自身的并发名额与工作区池，
不按子智能体数量拆分计数或容器。键约定：

- chat 并发热层：``agentscope:chat_concurrency:{owner}.max_running``
- 沙箱池大小热层：``agentscope:pool:{owner}.max_active_pods``
- 运行占用集合：``agentscope:chat_running:{owner}``（ZSET 租约成员）

``owner`` 对 agent 保持原平台兼容的裸 ``agent_code``；对编排使用带前缀的
``orchestration:{intent_type}``，避免与同名智能体键冲突。该 owner 是并发配置
键（不含用户维度）；workspace 的物理池/PVC 归属键由
:func:`.workspace_pool.physical_owner_key` 在 owner 前拼 user 维度得到，使
编排的 ``max_active_pods`` 独立生效的同时，同智能体不同用户的沙箱彼此隔离。

请求级编排目标通过 ContextVar 传给下游（workspace 适配层在装配子智能体时
读取），普通请求为空串、继续按 agent/family 键归属。
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Any

TARGET_AGENT = "agent"
TARGET_ORCHESTRATION = "orchestration"
VALID_TARGET_TYPES = frozenset({TARGET_AGENT, TARGET_ORCHESTRATION})
ORCHESTRATION_OWNER_PREFIX = "orchestration:"

# 未发布智能体的开发调试走全局共享调试池，owner 恒为 "debug"。
# 与业务 owner（裸 agent_code / orchestration:intent）命名空间隔离，
# 调试池容器配额由全局配置封顶，不随开发者创建的智能体数量增长。
DEBUG_OWNER = "debug"
DEBUG_OWNER_PREFIX = f"{DEBUG_OWNER}:"

CHAT_CONCURRENCY_PREFIX = "agentscope:chat_concurrency:"
POOL_PREFIX = "agentscope:pool:"
RUNNING_SLOT_PREFIX = "agentscope:chat_running:"
USER_RUNNING_PREFIX = "agentscope:chat_running:user:"
GLOBAL_RUNNING_KEY = "agentscope:chat_running:global"


def normalize_target(
    target_type: Any, target_code: Any
) -> tuple[str, str]:
    """校验并规范化目标类型与目标代码。"""
    normalized_type = str(target_type or "").strip().lower()
    if normalized_type not in VALID_TARGET_TYPES:
        raise ValueError(
            f"未知并发目标类型：{target_type!r}（可选：agent / orchestration）"
        )
    code = str(target_code or "").strip()
    if not code:
        raise ValueError("并发目标代码不能为空")
    return normalized_type, code


def owner_key(target_type: str, target_code: str) -> str:
    """把目标映射为 Redis 键与工作区池共用的归属键。"""
    normalized_type, code = normalize_target(target_type, target_code)
    if normalized_type == TARGET_AGENT:
        return code
    return f"{ORCHESTRATION_OWNER_PREFIX}{code}"


def debug_pool_owner(user_id: str = "") -> str:
    """调试池归属键：全局共享一个 ``debug``，不带用户维度。

    物理隔离由 session-slot 索引（槽位模式）或 ``physical_owner_key`` 拼接
    user（非槽位模式）保证；这里只作为配额分组键。保留 user_id 形参以兼容
    既有调用点，但不再拼进 owner。
    """
    return DEBUG_OWNER


def is_debug_owner(owner: str) -> bool:
    value = str(owner or "").strip()
    return value == DEBUG_OWNER or value.startswith(DEBUG_OWNER_PREFIX)


def chat_concurrency_key(target_type: str, target_code: str) -> str:
    return f"{CHAT_CONCURRENCY_PREFIX}{owner_key(target_type, target_code)}"


def pool_key(target_type: str, target_code: str) -> str:
    return f"{POOL_PREFIX}{owner_key(target_type, target_code)}"


def running_slot_key(target_type: str, target_code: str) -> str:
    return f"{RUNNING_SLOT_PREFIX}{owner_key(target_type, target_code)}"


def user_running_key(user_id: str) -> str:
    return f"{USER_RUNNING_PREFIX}{str(user_id or 'anonymous').strip()}"


def global_running_key() -> str:
    return GLOBAL_RUNNING_KEY


_orchestration_target: ContextVar[str] = ContextVar(
    "bocomadp_orchestration_target", default=""
)


def bind_current_orchestration(intent_type: str) -> Token:
    """绑定当前请求的编排目标，返回复位令牌。"""
    _, code = normalize_target(TARGET_ORCHESTRATION, intent_type)
    return _orchestration_target.set(code)


def reset_current_orchestration(token: Token) -> None:
    _orchestration_target.reset(token)


def current_orchestration_target() -> str:
    return _orchestration_target.get()


def workspace_owner_key(
    agent_code: str, family_code: str = "", orchestration_code: str = ""
) -> str:
    """推导 workspace 池/PVC 归属键。

    当前请求的编排目标优先（所有子智能体共享）；其次使用调用方解析出的
    会话编排目标；否则沿用家族根 Agent 键（智能体家族共享），最后回退执行者自身。
    """
    orchestration = (
        current_orchestration_target() or orchestration_code
    ).strip()
    if orchestration:
        return owner_key(TARGET_ORCHESTRATION, orchestration)
    return (family_code or agent_code or "agent").strip() or "agent"


__all__ = [
    "TARGET_AGENT",
    "TARGET_ORCHESTRATION",
    "VALID_TARGET_TYPES",
    "normalize_target",
    "owner_key",
    "DEBUG_OWNER",
    "DEBUG_OWNER_PREFIX",
    "debug_pool_owner",
    "is_debug_owner",
    "chat_concurrency_key",
    "pool_key",
    "running_slot_key",
    "user_running_key",
    "global_running_key",
    "bind_current_orchestration",
    "reset_current_orchestration",
    "current_orchestration_target",
    "workspace_owner_key",
]
