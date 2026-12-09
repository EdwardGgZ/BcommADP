"""平台业务在 SDK 启动流程中的注册步骤。

``StartupStep`` 是框架的启动扩展点，属于适配层；本模块只负责时序，
业务实现仍留在 ``bocomadp.products``，通过端口调用。
"""

from __future__ import annotations

from bocomagent.common.startup import StartupContext, StartupStep


class BuiltinAgentsStartup(StartupStep):
    """在配置快照装载前注册平台内置智能体。"""

    name = "bocomadp.builtin_agents"
    description = "注册平台内置智能体到 SDK 管理态配置"

    def order(self) -> int:
        # manage.tables=200，config.snapshot=400
        return 350

    async def init(self, ctx: StartupContext) -> None:
        from ...products.builtin_agents import ensure_builtin_agents

        await ensure_builtin_agents()


class PlatformToolsStartup(StartupStep):
    """配置快照与 runtime_control 就绪后注册平台工具。"""

    name = "bocomadp.platform_tools"
    description = "注册平台能力为 SDK 运行期工具"

    def order(self) -> int:
        # config.snapshot=400，runtime_control=1000
        return 1050

    async def init(self, ctx: StartupContext) -> None:
        from ...products.agent_tools import register_platform_tools

        await register_platform_tools()
