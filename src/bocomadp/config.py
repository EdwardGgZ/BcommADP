"""适配层配置。"""

from __future__ import annotations

import os
from dataclasses import dataclass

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

    @classmethod
    def from_env(cls) -> "PlatformSettings":
        return cls(
            storage_backend=os.getenv("BOCOMADP_STORAGE_BACKEND", "mysql").lower(),
            db_host=os.getenv("BOCOMADP_DB_HOST", "127.0.0.1"),
            db_port=int(os.getenv("BOCOMADP_DB_PORT", "3306")),
            db_name=os.getenv("BOCOMADP_DB_DATABASE", "bocomagent"),
            db_user=os.getenv("BOCOMADP_DB_USER", "bocomadp"),
            db_password=os.getenv("BOCOMADP_DB_PASSWORD", "bocomadp"),
        )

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
