"""生产级 MySQL 仓储（SQLAlchemy async + aiomysql）。

平台元数据建在独立表（``platform_*`` 前缀），不侵入 SDK 管理态 6 张表。
SQLAlchemy 延迟导入：未安装驱动的本地环境仍可导入本模块，调用时才报错。
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from .contracts import PlatformRepository

_TABLES = """
CREATE TABLE IF NOT EXISTS platform_agent_identity (
    agent_code   VARCHAR(100) NOT NULL,
    sdk_agent_id VARCHAR(64)  NOT NULL,
    name         VARCHAR(200) NOT NULL DEFAULT '',
    created_at   VARCHAR(32)  NOT NULL,
    updated_at   VARCHAR(32)  NOT NULL,
    PRIMARY KEY (agent_code),
    UNIQUE KEY uq_platform_identity_sdk (sdk_agent_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS platform_scene_binding (
    scene_code  VARCHAR(100) NOT NULL,
    agent_code  VARCHAR(100) NOT NULL,
    version_no  VARCHAR(32)  NOT NULL DEFAULT '',
    updated_at  VARCHAR(32)  NOT NULL,
    PRIMARY KEY (scene_code, agent_code),
    KEY idx_platform_binding_agent (agent_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS platform_agent_version (
    agent_code   VARCHAR(100) NOT NULL,
    version_no   VARCHAR(32)  NOT NULL,
    scene_code   VARCHAR(100) NOT NULL,
    payload_json TEXT         NOT NULL,
    package_json TEXT         NULL,
    published    TINYINT(1)   NOT NULL DEFAULT 0,
    created_at   VARCHAR(32)  NOT NULL,
    PRIMARY KEY (agent_code, version_no),
    KEY idx_platform_version_scene (scene_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""


def _require_sqlalchemy() -> tuple[Any, Any, Any]:
    try:
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import (
            AsyncSession,
            async_sessionmaker,
            create_async_engine,
        )
    except ImportError as exc:  # pragma: no cover - 取决于部署环境
        raise RuntimeError(
            "生产存储需要 sqlalchemy 与 aiomysql；请安装 bocomagent 运行依赖"
        ) from exc
    return create_async_engine, async_sessionmaker, AsyncSession


def _json(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)


def _loads(value: Any, default: Any) -> Any:
    if not value:
        return default
    import json

    return json.loads(value)


def dsn_from_env() -> str:
    """从 ``BOCOMADP_DB_*`` 环境变量构造平台存储 DSN。"""
    from ..config import PlatformSettings

    return PlatformSettings.from_env().dsn()


class MySqlRepository:
    """基于 SQLAlchemy async 的平台元数据仓储。"""

    def __init__(self, dsn: str | None = None) -> None:
        self._dsn = dsn or dsn_from_env()
        self._engine: Any = None
        self._session_factory: Any = None
        self._session: Any = None
        self._lock = asyncio.Lock()

    async def initialize(self) -> None:
        """建表（幂等），只在首次调用时创建引擎。"""
        if self._engine is not None:
            return
        create_async_engine, async_sessionmaker, _ = _require_sqlalchemy()
        self._engine = create_async_engine(
            self._dsn, echo=False, pool_pre_ping=True, pool_recycle=300
        )
        self._session_factory = async_sessionmaker(
            self._engine, expire_on_commit=False
        )
        from sqlalchemy import text

        async with self._engine.begin() as conn:
            for statement in _TABLES.split(";"):
                if statement.strip():
                    await conn.execute(text(statement))
            await self._ensure_scene_binding_pk(conn)

    @staticmethod
    async def _ensure_scene_binding_pk(conn: Any) -> None:
        """把旧的单列主键升级为 (scene_code, agent_code)，幂等。

        历史部署的 platform_scene_binding 主键只有 scene_code，一个场景
        只能持有一个绑定；这里按实际主键列判断，仅旧结构才重建主键。
        """
        from sqlalchemy import text

        result = await conn.execute(
            text(
                """
                SELECT COLUMN_NAME
                FROM information_schema.STATISTICS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'platform_scene_binding'
                  AND INDEX_NAME = 'PRIMARY'
                ORDER BY SEQ_IN_INDEX
                """
            )
        )
        columns = [row[0] for row in result]
        if columns == ["scene_code", "agent_code"]:
            return
        await conn.execute(
            text(
                """
                ALTER TABLE platform_scene_binding
                    DROP PRIMARY KEY,
                    ADD PRIMARY KEY (scene_code, agent_code)
                """
            )
        )

    def _sql(self) -> Any:
        from sqlalchemy import text

        return text

    async def _ensure_session(self) -> Any:
        await self.initialize()
        if self._session is None:
            self._session = self._session_factory()
        return self._session

    async def commit(self) -> None:
        session = await self._ensure_session()
        await session.commit()

    async def rollback(self) -> None:
        session = await self._ensure_session()
        await session.rollback()

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            self._session_factory = None

    async def upsert_identity(
        self, agent_code: str, sdk_agent_id: str, name: str
    ) -> dict[str, Any]:
        session = await self._ensure_session()
        now = datetime.utcnow().isoformat(timespec="seconds")
        await session.execute(
            self._sql()(
                """
                INSERT INTO platform_agent_identity
                    (agent_code, sdk_agent_id, name, created_at, updated_at)
                VALUES (:code, :sdk, :name, :now, :now)
                ON DUPLICATE KEY UPDATE
                    sdk_agent_id = VALUES(sdk_agent_id),
                    name = VALUES(name),
                    updated_at = VALUES(updated_at)
                """
            ),
            {"code": agent_code, "sdk": sdk_agent_id, "name": name, "now": now},
        )
        return {
            "agent_code": agent_code,
            "sdk_agent_id": sdk_agent_id,
            "name": name,
            "created_at": now,
            "updated_at": now,
        }

    async def get_identity(self, agent_code: str) -> dict[str, Any] | None:
        session = await self._ensure_session()
        result = await session.execute(
            self._sql()(
                "SELECT * FROM platform_agent_identity WHERE agent_code = :code"
            ),
            {"code": agent_code},
        )
        row = result.mappings().first()
        return dict(row) if row else None

    async def get_binding(
        self, scene_code: str, agent_code: str
    ) -> dict[str, Any] | None:
        session = await self._ensure_session()
        result = await session.execute(
            self._sql()(
                """
                SELECT * FROM platform_scene_binding
                WHERE scene_code = :scene AND agent_code = :code
                """
            ),
            {"scene": scene_code, "code": agent_code},
        )
        row = result.mappings().first()
        return dict(row) if row else None

    async def get_bindings(self, scene_code: str) -> list[dict[str, Any]]:
        session = await self._ensure_session()
        result = await session.execute(
            self._sql()(
                "SELECT * FROM platform_scene_binding WHERE scene_code = :scene"
            ),
            {"scene": scene_code},
        )
        return [dict(row) for row in result.mappings()]

    async def bind_scene(
        self, scene_code: str, agent_code: str, version_no: str
    ) -> dict[str, Any]:
        session = await self._ensure_session()
        now = datetime.utcnow().isoformat(timespec="seconds")
        await session.execute(
            self._sql()(
                """
                INSERT INTO platform_scene_binding
                    (scene_code, agent_code, version_no, updated_at)
                VALUES (:scene, :code, :version, :now)
                ON DUPLICATE KEY UPDATE
                    version_no = VALUES(version_no),
                    updated_at = VALUES(updated_at)
                """
            ),
            {
                "scene": scene_code,
                "code": agent_code,
                "version": version_no,
                "now": now,
            },
        )
        return {
            "scene_code": scene_code,
            "agent_code": agent_code,
            "version_no": version_no,
            "updated_at": now,
        }

    async def add_version(
        self,
        agent_code: str,
        version_no: str,
        scene_code: str,
        payload: dict[str, Any],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        session = await self._ensure_session()
        created_at = (now or datetime.utcnow()).isoformat(timespec="seconds")
        await session.execute(
            self._sql()(
                """
                INSERT INTO platform_agent_version
                    (agent_code, version_no, scene_code, payload_json,
                     package_json, published, created_at)
                VALUES (:code, :version, :scene, :payload, NULL, 0, :created)
                """
            ),
            {
                "code": agent_code,
                "version": version_no,
                "scene": scene_code,
                "payload": _json(payload),
                "created": created_at,
            },
        )
        return {
            "agent_code": agent_code,
            "version_no": version_no,
            "scene_code": scene_code,
            "payload": dict(payload),
            "published": False,
            "created_at": created_at,
        }

    @staticmethod
    def _version_row(row: Any) -> dict[str, Any]:
        data = dict(row)
        data["payload"] = _loads(data.get("payload_json"), {})
        package = _loads(data.get("package_json"), None)
        if package is not None:
            data["package"] = package
        data["published"] = bool(data.get("published"))
        return data

    async def get_version(
        self, agent_code: str, version_no: str
    ) -> dict[str, Any] | None:
        session = await self._ensure_session()
        result = await session.execute(
            self._sql()(
                """
                SELECT * FROM platform_agent_version
                WHERE agent_code = :code AND version_no = :version
                """
            ),
            {"code": agent_code, "version": version_no},
        )
        row = result.mappings().first()
        return self._version_row(row) if row else None

    async def list_versions(self, agent_code: str) -> list[dict[str, Any]]:
        session = await self._ensure_session()
        result = await session.execute(
            self._sql()(
                """
                SELECT * FROM platform_agent_version
                WHERE agent_code = :code ORDER BY created_at, version_no
                """
            ),
            {"code": agent_code},
        )
        return [self._version_row(row) for row in result.mappings().all()]

    async def list_all_versions(self) -> list[dict[str, Any]]:
        session = await self._ensure_session()
        result = await session.execute(
            self._sql()("SELECT * FROM platform_agent_version")
        )
        return [self._version_row(row) for row in result.mappings().all()]

    async def list_bindings(self) -> list[dict[str, Any]]:
        session = await self._ensure_session()
        result = await session.execute(
            self._sql()("SELECT * FROM platform_scene_binding")
        )
        return [dict(row) for row in result.mappings().all()]

    async def attach_package(
        self, agent_code: str, version_no: str, package: dict[str, Any]
    ) -> None:
        session = await self._ensure_session()
        await session.execute(
            self._sql()(
                """
                UPDATE platform_agent_version
                SET package_json = :package
                WHERE agent_code = :code AND version_no = :version
                """
            ),
            {
                "package": _json(package),
                "code": agent_code,
                "version": version_no,
            },
        )
