"""``BootstrapPort`` 的 bocomagent 实现。

框架要求自定义装配先调用 ``patch_toolkit()``，并在启动后断言
Agent 工厂非空；这里封装两处内部调用，业务入口不直接依赖 SDK。
"""

from __future__ import annotations


class BocomAgentBootstrap:
    """基于 SDK 兼容层与工厂池的装配自检。"""

    def patch_toolkit(self) -> None:
        from bocomagent.common.toolkit_compat import patch_toolkit

        patch_toolkit()

    def agent_factory_count(self) -> int:
        from bocomagent.executor.factory.agent_pool import get_agent_pool

        return get_agent_pool().size()
