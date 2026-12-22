"""平台产品仓储的一次性结构迁移（启动期幂等执行）。

``MySqlProductRepository.initialize`` 在幂等建表后调用 :func:`run_migrations`。
迁移函数接受任意 async connection（SQLAlchemy ``AsyncConnection``），
便于单测用 fake connection 校验 SQL 顺序。
"""

from __future__ import annotations

from typing import Any


async def migrate_concurrency_targets(conn: Any) -> None:
    """旧表 ``agent_code`` 结构迁移为 ``target_type + target_code``。

    幂等：已是新结构（无 ``agent_code`` 列）直接返回。旧行按 agent 目标
    回填，再切换唯一键并移除旧列。
    """
    from sqlalchemy import text

    result = await conn.execute(
        text("SHOW COLUMNS FROM platform_concurrency_limits")
    )
    columns = {row[0] for row in result}
    if "agent_code" not in columns:
        return
    if "target_type" not in columns:
        await conn.execute(
            text(
                "ALTER TABLE platform_concurrency_limits "
                "ADD COLUMN target_type VARCHAR(32) NOT NULL DEFAULT 'agent' "
                "AFTER user_id"
            )
        )
    if "target_code" not in columns:
        await conn.execute(
            text(
                "ALTER TABLE platform_concurrency_limits "
                "ADD COLUMN target_code VARCHAR(255) NOT NULL DEFAULT '' "
                "AFTER target_type"
            )
        )
    await conn.execute(
        text(
            "UPDATE platform_concurrency_limits SET target_code = agent_code "
            "WHERE target_code = '' OR target_code IS NULL"
        )
    )
    indexes = await conn.execute(
        text(
            "SELECT INDEX_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() "
            "AND TABLE_NAME = 'platform_concurrency_limits'"
        )
    )
    index_names = {row[0] for row in indexes}
    if "uq_pcl_target" not in index_names:
        await conn.execute(
            text(
                "ALTER TABLE platform_concurrency_limits "
                "ADD UNIQUE KEY uq_pcl_target (target_type, target_code)"
            )
        )
    if "uq_pcl_agent" in index_names:
        await conn.execute(
            text(
                "ALTER TABLE platform_concurrency_limits "
                "DROP INDEX uq_pcl_agent"
            )
        )
    await conn.execute(
        text(
            "ALTER TABLE platform_concurrency_limits "
            "DROP COLUMN agent_code"
        )
    )


async def _add_scene_code_column(conn: Any, table: str, after: str) -> None:
    """给已有表补 scene_code 列（幂等），新库由 DDL 直接带列。"""
    from sqlalchemy import text

    result = await conn.execute(text(f"SHOW COLUMNS FROM {table}"))
    columns = {row[0] for row in result}
    if "scene_code" in columns:
        return
    await conn.execute(
        text(
            f"ALTER TABLE {table} "
            "ADD COLUMN scene_code VARCHAR(100) NOT NULL DEFAULT 'unscoped' "
            f"AFTER {after}"
        )
    )


async def migrate_scene_code(conn: Any) -> None:
    """编排归属表与并发限额表补 scene_code 列（存量行归 unscoped）。"""
    await _add_scene_code_column(
        conn, "platform_orchestration_owners", "intent_type"
    )
    await _add_scene_code_column(
        conn, "platform_concurrency_limits", "target_code"
    )


async def run_migrations(conn: Any) -> None:
    await migrate_concurrency_targets(conn)
    await migrate_scene_code(conn)


__all__ = [
    "run_migrations",
    "migrate_concurrency_targets",
    "migrate_scene_code",
]
