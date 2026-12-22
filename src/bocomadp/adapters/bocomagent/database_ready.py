"""启动期数据库就绪等待。

数据库是外部依赖：本地 OceanBase 冷启动会经历端口已开、SQL 仍返回
``Server is initializing`` 的阶段；生产实例可能跨机器、就绪时序更不可控。
平台不通过 compose 的启动顺序假设数据库已就绪，而是按连接参数探活到
可执行 ``SELECT 1`` 为止，两种部署形态共用同一套逻辑。
"""

from __future__ import annotations

import asyncio
import logging
import os

from ...config import PlatformSettings

logger = logging.getLogger("bocomadp.database_ready")

_DEFAULT_TIMEOUT_SECONDS = 180.0
_DEFAULT_INTERVAL_SECONDS = 2.0


def _timeout_seconds() -> float:
    raw = os.getenv("ADP_DB_READY_TIMEOUT", "")
    try:
        return float(raw) if raw else _DEFAULT_TIMEOUT_SECONDS
    except ValueError:
        return _DEFAULT_TIMEOUT_SECONDS


def _interval_seconds() -> float:
    raw = os.getenv("ADP_DB_READY_INTERVAL", "")
    try:
        value = float(raw) if raw else _DEFAULT_INTERVAL_SECONDS
    except ValueError:
        value = _DEFAULT_INTERVAL_SECONDS
    return max(value, 0.2)


def _sdk_dsn() -> str:
    """复用 SDK 的连接参数，避免平台另起一套配置真源。"""
    from urllib.parse import quote_plus

    from bocomagent.common.config import settings as sdk_settings

    return (
        f"mysql+aiomysql://{quote_plus(sdk_settings.OB_MYSQL_USER)}"
        f":{quote_plus(sdk_settings.OB_MYSQL_PASSWORD)}"
        f"@{sdk_settings.OB_MYSQL_HOST}:{sdk_settings.OB_MYSQL_PORT}"
        f"/{sdk_settings.OB_MYSQL_DATABASE}?charset=utf8mb4"
    )


async def _probe(dsn: str) -> None:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(dsn)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    finally:
        await engine.dispose()


async def wait_until_database_ready() -> None:
    """等待 SDK 运行态库与平台管理端库均可查询，超时则抛错终止启动。

    外部数据库在就绪前可能抛出连接拒绝、认证未就绪、SQL initializing 等多类
    暂态错误，这里一律重试；只有超过等待窗口才终止，避免异常类型差异导致
    启动期误判失败。
    """
    targets = (
        ("SDK 运行态库", _sdk_dsn()),
        ("平台管理端库", PlatformSettings.from_env().dsn()),
    )
    timeout = _timeout_seconds()
    interval = _interval_seconds()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout

    for label, dsn in targets:
        attempt = 0
        while True:
            try:
                await _probe(dsn)
                logger.info("%s 已就绪", label)
                break
            except Exception as exc:  # noqa: BLE001 - 外部库暂态错误一律重试
                attempt += 1
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise RuntimeError(
                        f"{label} 在 {timeout:.0f}s 内未就绪，最后一轮错误: {exc}"
                    ) from exc
                if attempt == 1 or attempt % 15 == 0:
                    logger.warning(
                        "%s 尚未就绪（第 %d 次），%.0fs 后重试: %s",
                        label,
                        attempt,
                        remaining,
                        exc,
                    )
                await asyncio.sleep(min(interval, remaining))
