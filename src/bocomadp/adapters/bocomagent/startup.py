"""平台业务在 SDK 启动流程中的注册步骤。

``StartupStep`` 是框架的启动扩展点，属于适配层；本模块只负责时序，
业务实现仍留在 ``bocomadp.products``，通过端口调用。
"""

from __future__ import annotations

from bocomagent.common.startup import StartupContext, StartupStep


class DatabaseReadyStartup(StartupStep):
    """等待主库可查询后再让 infra.boot 建表。

    OB 冷启动会经历端口已开但 SQL 返回 ``Server is initializing`` 的阶段；
    生产 OB 还可能是跨机器外部实例，就绪时序更不可控。平台不假设数据库由
    compose 同机拉起，只在联网层按连接参数探活，本地与外部实例同一套逻辑。
    """

    name = "bocomadp.database_ready"
    description = "等待主库脱离 initializing 并可查询"
    critical = True

    def order(self) -> int:
        # 早于 infra.boot(100) 的数据库校验，避免 DB 未就绪时 critical 失败
        return 98

    async def init(self, ctx: StartupContext) -> None:
        from .database_ready import wait_until_database_ready

        await wait_until_database_ready()


class OceanBaseDdlCompatStartup(StartupStep):
    """在 SDK 建表前注册 OceanBase DDL 方言兼容。"""

    name = "bocomadp.oceanbase_ddl"
    description = "重写微秒时间戳默认值以兼容 OceanBase"
    critical = True

    def order(self) -> int:
        # infra.boot=100 内执行 create_all，必须先于它注册事件
        return 99

    async def init(self, ctx: StartupContext) -> None:
        from .oceanbase_ddl import install_oceanbase_ddl_compat

        install_oceanbase_ddl_compat()


class EnvMcpConfigStartup(StartupStep):
    """按部署参数渲染环境相关 MCP 配置（euvd-memory / amap）。"""

    name = "bocomadp.env_mcp_config"
    description = "把 app_env/平台环境变量中的 MCP 地址与凭证渲染为 SDK MCP 配置"

    def order(self) -> int:
        # manage.tables=200 会按文件灌库，渲染必须早于它
        return 150

    async def init(self, ctx: StartupContext) -> None:
        from .mcp_env_config import render_env_mcps

        render_env_mcps()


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


class LlmSceneProviderStartup(StartupStep):
    """在 SDK 动态 key 装配后接入场景码感知 provider。"""

    name = "bocomadp.llm_scene_provider"
    description = "按请求目标场景码解析 E-LLM 凭证"
    critical = False

    def order(self) -> int:
        # llm.providers=600：必须在 SDK 装配完 EllmKeyProvider 之后
        return 610

    async def init(self, ctx: StartupContext) -> None:
        from .llm_provider import install_scene_aware_llm_provider

        install_scene_aware_llm_provider()


class WorkspacePrewarmStartup(StartupStep):
    """工作区池启动预热（槽位模式按槽位，否则按 user::owner）。

    预热按槽位串行创建容器/Pod、网关并初始化 workspace，耗时与槽位数线性
    相关；放在后台任务执行，不阻塞 FastAPI lifespan，服务与前端立即可用。
    首个用户命中尚未预热完的槽位时走正常补建路径。关停时先取消预热再回收
    工作区，避免与关闭流程竞争。
    """

    name = "bocomadp.workspace_prewarm"
    description = "后台预热 workspace 池容器与网关（不阻塞服务就绪）"

    def order(self) -> int:
        # workspace.runtime=1100 之后，配置快照/agent runner 已就绪
        return 1150

    async def init(self, ctx: StartupContext) -> None:
        import asyncio
        import logging

        from .session_slot.session_slot_workspace import (
            prewarm_session_slots,
            slot_mode_enabled,
        )
        from .workspace.workspace_k8s import prewarm_local_docker_pools

        async def _prewarm() -> None:
            try:
                if slot_mode_enabled():
                    # 槽位模式：按槽位数预建容器/Pod 并预热网关；两个后端统一走接入层。
                    await prewarm_session_slots()
                else:
                    # 非槽位模式：沿用按 user::owner 的本地 Docker 池预热。
                    await prewarm_local_docker_pools()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - 预热失败不阻断服务
                logging.getLogger("bocomadp.workspace_prewarm").warning(
                    "startup workspace prewarm failed", exc_info=True
                )

        self._prewarm_task: asyncio.Task | None = asyncio.create_task(
            _prewarm(), name="bocomadp.workspace_prewarm"
        )

    async def shutdown(self, ctx: StartupContext) -> None:
        import asyncio
        import contextlib

        from .workspace.workspace_k8s import close_k8s_workspaces
        from .session_slot.session_slot_workspace import close_session_slot_workspace

        task = getattr(self, "_prewarm_task", None)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await close_session_slot_workspace()
        await close_k8s_workspaces()


class PlatformTablesStartup(StartupStep):
    """校验平台管理端 platform_* 表已按 DDL 预建（生产不做运行时建表）。"""

    name = "bocomadp.platform_tables"
    description = "校验平台管理端表（只查不建）"
    critical = True

    def order(self) -> int:
        # infra.boot=100 之后、bootstrap_admin(210) 之前
        return 115

    async def init(self, ctx: StartupContext) -> None:
        from ...config import PlatformSettings

        if PlatformSettings.from_env().storage_backend != "mysql":
            return
        from ...products.store import get_product_repository
        from ...storage import get_repository

        for repository in (get_product_repository(), get_repository()):
            initialize = getattr(repository, "initialize", None)
            if initialize is not None:
                await initialize()


class BootstrapAdminStartup(StartupStep):
    """冷启动按部署参数确保引导管理员角色就位（非 mock 数据）。"""

    name = "bocomadp.bootstrap_admin"
    description = "按 BOCOMADP_BOOTSTRAP_ADMIN 确保引导管理员存在"

    def order(self) -> int:
        # manage.tables=200 之后建表完成；config.snapshot=400 之前角色即可用。
        return 210

    async def init(self, ctx: StartupContext) -> None:
        from ...products.identity import ensure_default_roles

        await ensure_default_roles()


class PlatformConfigStartup(StartupStep):
    """启动期平台配置校验（prd 非法配置终止启动）。"""

    name = "bocomadp.config_validate"
    description = "校验平台运行配置并输出非生产告警"
    critical = True

    def order(self) -> int:
        # infra.boot=100，manage.tables=200 之前
        return 120

    async def init(self, ctx: StartupContext) -> None:
        import logging

        from ...config import PlatformSettings

        for warning in PlatformSettings.from_env().validate():
            logging.getLogger("bocomadp.config").warning(warning)


class ConcurrencyRuntimeStartup(StartupStep):
    """启动期把并发配置真源回填到闸机/池大小热层。"""

    name = "bocomadp.concurrency_runtime"
    description = "回填并发限额真源到 Redis 热层"

    def order(self) -> int:
        return 1120

    async def init(self, ctx: StartupContext) -> None:
        from .concurrency.concurrency_config import sync_runtime

        await sync_runtime()


class PlatformRuntimeStartup(StartupStep):
    """平台运行态装配自检与定时任务启动。"""

    name = "bocomadp.runtime_lifecycle"
    description = "校验 Agent 工厂装配并启动平台定时任务"
    critical = True

    def order(self) -> int:
        return 1160

    async def init(self, ctx: StartupContext) -> None:
        from ...bootstrap import assert_agent_factories
        from ...products.schedules import start_scheduler

        assert_agent_factories()
        await start_scheduler()

    async def shutdown(self, ctx: StartupContext) -> None:
        from ...products.schedules import stop_scheduler
        from ...products.store import close_product_repository
        from ...storage import close_repository

        await stop_scheduler()
        await close_repository()
        await close_product_repository()


class AlertingStartup(StartupStep):
    """启动平台预警告警周期评估任务（非关键步骤，失败不影响服务启动）。"""

    name = "bocomadp.alerting"
    description = "启动预警告警评估任务并播种默认规则"

    def order(self) -> int:
        # 平台运行态（1160）之后，规则仓储与并发热层均已就绪
        return 1170

    async def init(self, ctx: StartupContext) -> None:
        from ...alerting.evaluator import get_evaluator
        from ...alerting.rules import load_rules_versioned

        try:
            await load_rules_versioned()
        except Exception:  # noqa: BLE001 - 播种失败只告警，评估器仍用内置规则
            import logging

            logging.getLogger("bocomadp.alerting").warning(
                "alerting: seed default rules failed", exc_info=True
            )
        get_evaluator().start()

    async def shutdown(self, ctx: StartupContext) -> None:
        from ...alerting import notifier
        from ...alerting.evaluator import get_evaluator

        await get_evaluator().stop()
        await notifier.close_clients()
