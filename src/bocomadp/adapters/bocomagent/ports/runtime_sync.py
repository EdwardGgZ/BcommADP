"""``RuntimeSyncPort`` 的 bocomagent 实现。

平台管理端写智能体配置经 SDK manage API 落库；SDK 的 database 模式配置同步
是异步热更新，写请求返回时运行态快照可能尚未装载新智能体。平台在写操作
完成后调用 ``reload_agent``，确保紧随其后的会话创建/对话请求立即可见。
"""

from __future__ import annotations


class BocomAgentRuntimeSync:
    """基于 SDK runtime_control 的智能体运行态同步。"""

    async def reload_agent(self, agent_code: str) -> None:
        from bocomagent.config_runtime import bootstrap, registries

        if not registries.is_initialized() or bootstrap.get_provider() is None:
            return
        from bocomagent.runtime_control import reload_agent

        await reload_agent(agent_code)
