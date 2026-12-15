"""``MemoryPolicyPort`` 的 bocomagent 1.3.1 实现。

SDK 只提供 ``memory.config_store`` 的 Python API，没有 HTTP 路由。1.3.1
运行态按属性读取策略（``policy.injection_enabled``），裸 dict 会在记忆
中间件里触发 ``AttributeError``；因此写入前必须构造框架的
``MemoryAgentPolicy``。

热更走框架公开入口 ``refresh_memory_policies``（换表 + 补注册 + 移除对账）。
``MEMORY_ENABLED=False`` 时该入口是 no-op，所以先 ``replace_policies``
保证平台读写一致，再触发热更。
"""

from __future__ import annotations

from typing import Any

#: 策略模型字段；``agentName`` 等展示字段不属于策略，构造前剔除
_POLICY_FIELDS = (
    "injection_enabled",
    "extraction_enabled",
    "update_rounds",
    "memory_prompt",
    "top_k",
)


def _to_policy(agent_code: str, raw: dict[str, Any]) -> Any:
    """平台 JSON 转框架策略模型，未知字段不进入策略。"""
    from bocomagent.config_runtime.spec.agent_spec import parse_memory_policy

    policy = parse_memory_policy(
        {key: raw[key] for key in _POLICY_FIELDS if key in raw},
        agent_code,
    )
    if policy is None:
        raise ValueError(f"agent {agent_code!r} 的记忆策略不能为空")
    return policy


class BocomAgentMemoryPolicy:
    """基于 SDK 记忆配置存储的策略读写。"""

    def get(self, agent_code: str) -> dict[str, Any] | None:
        from bocomagent.memory.config_store import get_policy

        policy = get_policy(agent_code)
        return policy.model_dump() if policy is not None else None

    def list(self) -> dict[str, dict[str, Any]]:
        from bocomagent.memory.config_store import list_policies

        return {
            agent_code: policy.model_dump()
            for agent_code, policy in list_policies().items()
        }

    async def replace(self, policies: dict[str, dict[str, Any]]) -> None:
        from bocomagent.memory import refresh_memory_policies
        from bocomagent.memory.config_store import replace_policies

        converted = {
            agent_code: _to_policy(agent_code, raw)
            for agent_code, raw in policies.items()
        }
        replace_policies(converted)
        await refresh_memory_policies(converted)
