"""``MemoryPolicyPort`` 的 bocomagent 进程内实现。

SDK 只提供 ``memory.config_store`` 的 Python API，没有 HTTP 路由；平台
路由直接复用该存储，保证写后运行态立即生效，不另存副本。
"""

from __future__ import annotations

from typing import Any


class BocomAgentMemoryPolicy:
    """基于 SDK 记忆配置存储的策略读写。"""

    def get(self, agent_id: str) -> dict[str, Any] | None:
        from bocomagent.memory.config_store import get_policy

        return get_policy(agent_id)

    def list(self) -> dict[str, dict[str, Any]]:
        from bocomagent.memory.config_store import list_policies

        return dict(list_policies())

    def replace(self, policies: dict[str, dict[str, Any]]) -> None:
        from bocomagent.memory.config_store import replace_policies

        replace_policies(policies)
