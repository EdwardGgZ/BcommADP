"""适配层配置。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

DEFAULT_SDK_BASE_URL = "http://127.0.0.1:8012"
DEFAULT_API_PREFIX = "/api"
DEFAULT_MANAGE_PREFIX = "/api/manage"


@dataclass(frozen=True)
class PlatformSettings:
    """平台自身运行配置。

    存储使用独立的 ``BOCOMADP_DB_*`` 前缀，与 SDK 运行态库
    （``OB_MYSQL_*``）解耦：两者可指向同一实例，也可完全分离。
    """

    storage_backend: str = "mysql"
    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_name: str = "bocomagent"
    db_user: str = "bocomadp"
    db_password: str = "bocomadp"

    workspace_backend: str = "k8s"
    workspace_isolation: str = "session"
    chat_concurrency_limit: int = 1
    chat_global_concurrency_limit: int = 10
    chat_per_user_concurrency_limit: int = 3
    # 调试池上限：未发布智能体的开发调试会话共用，不随智能体数量增长。
    debug_pool_max_running: int = 2
    debug_pool_max_active_pods: int = 2
    online_search_api_base_url: str = ""
    online_search_timeout_seconds: float = 15.0
    # 部署环境身份：由部署参数 ENV 决定，代码内不做其他 dev/prod 分支。
    is_production: bool = False
    # 非生产环境是否种入固定测试身份；生产环境永不种入。
    seed_mock_data: bool = True
    # 冷启动引导管理员：必须是可经 GUWP 登录的真实 userCode，不写死为 "admin"。
    bootstrap_admin: str = ""
    # 业务池容器总上限（已审核通过的目标按并发配置分配池容器数，默认 15）。
    business_pool_max_active_pods: int = 15

    @classmethod
    def from_env(cls) -> "PlatformSettings":
        return cls(
            storage_backend=os.getenv("BOCOMADP_STORAGE_BACKEND", "mysql").lower(),
            db_host=os.getenv("BOCOMADP_DB_HOST", "127.0.0.1"),
            db_port=int(os.getenv("BOCOMADP_DB_PORT", "3306")),
            db_name=os.getenv("BOCOMADP_DB_DATABASE", "bocomagent"),
            db_user=os.getenv("BOCOMADP_DB_USER", "bocomadp"),
            db_password=os.getenv("BOCOMADP_DB_PASSWORD", "bocomadp"),
            workspace_backend=os.getenv("WORKSPACE_BACKEND", "k8s").strip().lower()
            or "k8s",
            workspace_isolation=os.getenv("WORKSPACE_ISOLATION", "session")
            .strip()
            .lower()
            or "session",
            chat_concurrency_limit=int(
                os.getenv("CHAT_CONCURRENCY_LIMIT", "1")
            ),
            chat_global_concurrency_limit=int(
                os.getenv("CHAT_GLOBAL_CONCURRENCY_LIMIT", "10")
            ),
            chat_per_user_concurrency_limit=int(
                os.getenv("CHAT_PER_USER_CONCURRENCY_LIMIT", "3")
            ),
            debug_pool_max_running=int(
                os.getenv("ADP_DEBUG_POOL_MAX_RUNNING", "2")
            ),
            debug_pool_max_active_pods=int(
                os.getenv("ADP_DEBUG_POOL_MAX_ACTIVE_PODS", "2")
            ),
            online_search_api_base_url=os.getenv(
                "ONLINE_SEARCH_API_BASE_URL", ""
            ).strip(),
            online_search_timeout_seconds=float(
                os.getenv("ONLINE_SEARCH_API_TIMEOUT", "15")
            ),
            is_production=os.getenv("ENV", "").strip().lower() == "prd",
            seed_mock_data=os.getenv(
                "ADP_SEED_MOCK_DATA", "true"
            ).strip().lower() not in ("0", "false", "no", "off"),
            bootstrap_admin=os.getenv("BOCOMADP_BOOTSTRAP_ADMIN", "").strip(),
            business_pool_max_active_pods=int(
                os.getenv("ADP_BUSINESS_POOL_MAX_ACTIVE_PODS", "15")
            ),
        )

    def workspace_config(self, *, enabled: bool = True) -> dict[str, Any] | None:
        """构造 Agent ``config.workspace`` 配置块。

        SDK ``WorkspaceSpec`` 只表达启用态（``enabled=True``）；关闭 workspace
        对应配置块为空（``None``），不做「带 enabled=False 的伪配置」。
        """
        if not enabled:
            return None
        return {
            "enabled": True,
            "backend": self.workspace_backend,
            "isolation": self.workspace_isolation,
        }

    def validate(self) -> list[str]:
        """校验运行配置，返回启动提示；生产环境非法配置直接抛错。"""
        warnings: list[str] = []
        if self.workspace_backend == "local":
            message = (
                "WORKSPACE_BACKEND=local 无容器隔离，仅限本地联调；"
                "生产必须切换为隔离沙箱后端（k8s 或 opentrek_http）"
            )
            if self.is_production:
                raise ValueError(message)
            warnings.append(message)
        elif self.workspace_backend == "local_docker":
            message = (
                "WORKSPACE_BACKEND=local_docker 依赖 Docker socket（等同宿主 root）；"
                "允许作为生产临时沙箱后端，但应尽快迁移到 k8s，"
                "迁移前须确认 docker.sock 的宿主 root 风险已被隔离"
            )
            warnings.append(message)
        elif self.workspace_backend == "k8s":
            kubeconfig = (
                os.getenv("ADP_K8S_KUBECONFIG") or os.getenv("KUBECONFIG") or ""
            ).strip()
            if not kubeconfig:
                message = (
                    "WORKSPACE_BACKEND=k8s 未配置 ADP_K8S_KUBECONFIG："
                    "K8s 沙箱无法创建 Pod"
                )
                if self.is_production:
                    raise ValueError(message)
                warnings.append(message)
        if (
            self.chat_global_concurrency_limit > 0
            and self.chat_per_user_concurrency_limit
            > self.chat_global_concurrency_limit
        ):
            raise ValueError(
                "CHAT_PER_USER_CONCURRENCY_LIMIT 不能大于 "
                "CHAT_GLOBAL_CONCURRENCY_LIMIT（0 表示不限）"
            )
        if not self.online_search_api_base_url:
            warnings.append(
                "ONLINE_SEARCH_API_BASE_URL 未配置：platform_online_search "
                "将返回不可用提示"
            )
        return warnings

    def dsn(self) -> str:
        """构造 aiomysql DSN；账号密码按 URL 规则转义。"""
        from urllib.parse import quote_plus

        return (
            f"mysql+aiomysql://{quote_plus(self.db_user)}"
            f":{quote_plus(self.db_password)}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}?charset=utf8mb4"
        )


@dataclass(frozen=True)
class SdkAdapterSettings:
    """连接目标 SDK 服务所需的最小配置。"""

    base_url: str = DEFAULT_SDK_BASE_URL
    api_prefix: str = DEFAULT_API_PREFIX
    manage_prefix: str = DEFAULT_MANAGE_PREFIX
    admin_token: str | None = None
    admin_token_header: str = "X-Admin-Token"
    timeout_seconds: float = 10.0

    @classmethod
    def from_env(cls) -> "SdkAdapterSettings":
        """从环境变量构造配置。"""
        return cls(
            base_url=os.getenv("BOCOMADP_SDK_BASE_URL", DEFAULT_SDK_BASE_URL),
            api_prefix=os.getenv("BOCOMADP_SDK_API_PREFIX", DEFAULT_API_PREFIX),
            manage_prefix=os.getenv(
                "BOCOMADP_SDK_MANAGE_PREFIX", DEFAULT_MANAGE_PREFIX
            ),
            admin_token=os.getenv("BOCOMADP_ADMIN_TOKEN") or None,
            admin_token_header=os.getenv(
                "BOCOMADP_ADMIN_TOKEN_HEADER", "X-Admin-Token"
            ),
            timeout_seconds=float(
                os.getenv("BOCOMADP_SDK_TIMEOUT_SECONDS", "10.0")
            ),
        )
