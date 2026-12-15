"""平台产品化数据仓储。

原平台统一用 ``id/created_at/updated_at + payload JSON`` 结构。
本模块沿用该结构，在 MySQL 上做通用 CRUD，避免为每张表写重复代码。
生产用 MySQL，测试/本地无 DB 时用内存实现。
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

from ..storage.mysql import dsn_from_env


def new_id() -> str:
    return uuid.uuid4().hex


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="microseconds")


TABLES: dict[str, str] = {
    "credentials": "platform_credentials",
    "knowledge_bases": "platform_knowledge_bases",
    "knowledge_documents": "platform_knowledge_documents",
    "mcps": "platform_mcps",
    "skills": "platform_skills",
    "schedules": "platform_schedules",
    "hub_cards": "platform_hub_cards",
    "operation_logs": "platform_operation_logs",
    "agent_configs": "platform_agent_configs",
    "agent_credentials": "platform_agent_credentials",
    "users": "platform_users",
    "roles": "platform_roles",
    "market_agents": "platform_market_agents",
    "market_reviews": "platform_market_reviews",
    "reviewers": "platform_reviewers",
    "templates": "platform_templates",
    "template_categories": "platform_template_categories",
    "teams": "platform_teams",
    "team_members": "platform_team_members",
    "concurrency_limits": "platform_concurrency_limits",
    "usage_records": "platform_usage_records",
    "uploads": "platform_uploads",
    "hub_favorites": "platform_hub_favorites",
}

# 各表实际列（与 deploy/mysql/init/002-platform-products.sql 保持一致）。
# insert 时只写存在的列，其余字段进 payload。
_COLUMNS: dict[str, tuple[str, ...]] = {
    "credentials": ("id", "user_id", "created_at", "updated_at", "payload"),
    "knowledge_bases": ("id", "user_id", "created_at", "updated_at", "payload"),
    "knowledge_documents": (
        "id", "user_id", "knowledge_base_id", "status",
        "created_at", "updated_at", "payload",
    ),
    "mcps": ("id", "user_id", "name", "created_at", "updated_at", "payload"),
    "skills": ("id", "user_id", "name", "created_at", "updated_at", "payload"),
    "schedules": ("id", "user_id", "agent_code", "created_at", "updated_at", "payload"),
    "hub_cards": ("id", "hub_id", "card_type", "created_at", "updated_at", "payload"),
    "operation_logs": ("id", "user_id", "agent_code", "action", "created_at", "payload"),
    "agent_configs": (
        "id", "user_id", "agent_code", "config_type",
        "created_at", "updated_at", "payload",
    ),
    "agent_credentials": (
        "id", "user_id", "agent_code", "credential_id", "created_at", "payload",
    ),
    "users": ("id", "user_id", "created_at", "updated_at", "payload"),
    "roles": ("id", "user_id", "created_at", "updated_at", "payload"),
    "market_agents": ("id", "user_id", "agent_code", "status", "created_at", "updated_at", "payload"),
    "market_reviews": ("id", "user_id", "agent_code", "review_type", "status", "created_at", "updated_at", "payload"),
    "reviewers": ("id", "user_id", "created_at", "updated_at", "payload"),
    "templates": ("id", "user_id", "created_at", "updated_at", "payload"),
    "template_categories": ("id", "user_id", "created_at", "updated_at", "payload"),
    "teams": ("id", "user_id", "agent_code", "created_at", "updated_at", "payload"),
    "team_members": ("id", "user_id", "agent_code", "created_at", "updated_at", "payload"),
    "concurrency_limits": ("id", "user_id", "agent_code", "created_at", "updated_at", "payload"),
    "usage_records": ("id", "user_id", "agent_code", "created_at", "updated_at", "payload"),
    "uploads": ("id", "user_id", "created_at", "updated_at", "payload"),
    "hub_favorites": ("id", "user_id", "created_at", "updated_at", "payload"),
}


@runtime_checkable
class ProductRepository(Protocol):
    async def insert(self, domain: str, record: dict[str, Any]) -> dict[str, Any]: ...

    async def get(self, domain: str, record_id: str) -> dict[str, Any] | None: ...

    async def list(
        self, domain: str, *, filters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]: ...

    async def update(
        self, domain: str, record_id: str, changes: dict[str, Any]
    ) -> dict[str, Any] | None: ...

    async def delete(self, domain: str, record_id: str) -> bool: ...

    async def close(self) -> None: ...


class InMemoryProductRepository:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._data: dict[str, dict[str, dict[str, Any]]] = {
            key: {} for key in TABLES
        }

    async def insert(self, domain: str, record: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            table = self._data.setdefault(domain, {})
            table[record["id"]] = dict(record)
            return dict(record)

    async def get(self, domain: str, record_id: str) -> dict[str, Any] | None:
        async with self._lock:
            record = self._data.get(domain, {}).get(record_id)
            return dict(record) if record else None

    async def list(
        self, domain: str, *, filters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        async with self._lock:
            records = list(self._data.get(domain, {}).values())
        if filters:
            records = [
                r for r in records
                if all(r.get(k) == v for k, v in filters.items())
            ]
        return sorted(records, key=lambda r: r.get("created_at", ""))

    async def update(
        self, domain: str, record_id: str, changes: dict[str, Any]
    ) -> dict[str, Any] | None:
        async with self._lock:
            table = self._data.get(domain, {})
            if record_id not in table:
                return None
            table[record_id].update(changes)
            table[record_id]["updated_at"] = now_iso()
            return dict(table[record_id])

    async def delete(self, domain: str, record_id: str) -> bool:
        async with self._lock:
            return self._data.get(domain, {}).pop(record_id, None) is not None

    async def close(self) -> None:
        return None


class MySqlProductRepository:
    """基于 SQLAlchemy async 的产品仓储，启动时幂等建表。"""

    def __init__(self, dsn: str | None = None) -> None:
        self._dsn = dsn or dsn_from_env()
        self._engine: Any = None
        self._session_factory: Any = None

    async def initialize(self) -> None:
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
            for statement in _DDL.split(";"):
                if statement.strip():
                    await conn.execute(text(statement))

    def _sql(self) -> Any:
        from sqlalchemy import text

        return text

    def _session(self) -> Any:
        if self._session_factory is None:
            raise RuntimeError("repository not initialized")
        return self._session_factory()

    async def insert(self, domain: str, record: dict[str, Any]) -> dict[str, Any]:
        await self.initialize()
        table = TABLES[domain]
        values = {
            "id": record["id"],
            "user_id": record.get("user_id", ""),
            "name": record.get("name", ""),
            "agent_code": record.get("agent_code", ""),
            "knowledge_base_id": record.get("knowledge_base_id", ""),
            "status": record.get("status", "pending"),
            "review_type": record.get("review_type", "publish"),
            "hub_id": record.get("hub_id", ""),
            "card_type": record.get("card_type", ""),
            "action": record.get("action", ""),
            "config_type": record.get("config_type", ""),
            "credential_id": record.get("credential_id", ""),
            "created_at": record.get("created_at", now_iso()),
            "updated_at": record.get("updated_at", now_iso()),
            "payload": _json(_payload(record)),
        }
        allowed = set(_COLUMNS.get(domain, tuple(values)))
        required = {"id", "created_at", "updated_at", "payload"}
        columns = [
            k for k, v in values.items()
            if k in allowed and (k in required or (v is not None and v != ""))
        ]
        placeholders = ", ".join(f":{c}" for c in columns)
        col_list = ", ".join(columns)
        async with self._session() as session:
            await session.execute(
                self._sql()(
                    f"INSERT INTO {table} ({col_list}) VALUES ({placeholders})"
                ),
                {k: values[k] for k in columns},
            )
            await session.commit()
        return record

    async def get(self, domain: str, record_id: str) -> dict[str, Any] | None:
        await self.initialize()
        table = TABLES[domain]
        async with self._session() as session:
            result = await session.execute(
                self._sql()(f"SELECT * FROM {table} WHERE id = :id"), {"id": record_id}
            )
            row = result.mappings().first()
            return _from_row(row) if row else None

    async def list(
        self, domain: str, *, filters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        await self.initialize()
        table = TABLES[domain]
        sql = f"SELECT * FROM {table}"
        params: dict[str, Any] = {}
        if filters:
            clauses = []
            for key, value in filters.items():
                clauses.append(f"{key} = :{key}")
                params[key] = value
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at"
        async with self._session() as session:
            result = await session.execute(self._sql()(sql), params)
            return [_from_row(row) for row in result.mappings().all()]

    async def update(
        self, domain: str, record_id: str, changes: dict[str, Any]
    ) -> dict[str, Any] | None:
        current = await self.get(domain, record_id)
        if current is None:
            return None
        current.update(changes)
        current["updated_at"] = now_iso()
        await self.delete(domain, record_id)
        await self.insert(domain, current)
        return current

    async def delete(self, domain: str, record_id: str) -> bool:
        await self.initialize()
        table = TABLES[domain]
        async with self._session() as session:
            result = await session.execute(
                self._sql()(f"DELETE FROM {table} WHERE id = :id"), {"id": record_id}
            )
            await session.commit()
            return result.rowcount > 0

    async def close(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            self._session_factory = None


def _json(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)


def _payload(record: dict[str, Any]) -> dict[str, Any]:
    """提升到列以外的字段进 payload。"""
    lifted = {
        "id", "user_id", "name", "agent_code", "knowledge_base_id",
        "status", "hub_id", "card_type", "action", "created_at", "updated_at",
        "config_type", "credential_id", "review_type",
    }
    return {k: v for k, v in record.items() if k not in lifted}


def _from_row(row: Any) -> dict[str, Any]:
    data = dict(row)
    payload = data.pop("payload", {})
    if isinstance(payload, str):
        import json

        payload = json.loads(payload)
    for key, value in payload.items():
        data.setdefault(key, value)
    for key in ("created_at", "updated_at"):
        if isinstance(data.get(key), datetime):
            data[key] = data[key].isoformat(timespec="microseconds")
    return data


def _require_sqlalchemy() -> tuple[Any, Any, Any]:
    try:
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("产品化存储需要 sqlalchemy 与 aiomysql") from exc
    return create_async_engine, async_sessionmaker, None


_DDL = """
CREATE TABLE IF NOT EXISTS platform_credentials (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_pc_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_knowledge_bases (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_pkb_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_knowledge_documents (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    knowledge_base_id VARCHAR(255) NOT NULL, status VARCHAR(16) NOT NULL DEFAULT 'pending',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_pkd_kb (knowledge_base_id), KEY ix_pkd_status (status)
);
CREATE TABLE IF NOT EXISTS platform_mcps (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL, name VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_pmcp_user_name (user_id, name)
);
CREATE TABLE IF NOT EXISTS platform_skills (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL, name VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_pskill_user_name (user_id, name)
);
CREATE TABLE IF NOT EXISTS platform_schedules (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL, agent_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_psched_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_hub_cards (
    id VARCHAR(255) NOT NULL, hub_id VARCHAR(100) NOT NULL, card_type VARCHAR(16) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_phub_type (hub_id, card_type)
);
CREATE TABLE IF NOT EXISTS platform_operation_logs (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL, agent_code VARCHAR(255),
    action VARCHAR(100) NOT NULL, created_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_pol_created (created_at)
);
CREATE TABLE IF NOT EXISTS platform_agent_configs (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    agent_code VARCHAR(255) NOT NULL, config_type VARCHAR(64) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL,
    PRIMARY KEY (id), UNIQUE KEY uq_pac_agent_type (agent_code, config_type)
);
CREATE TABLE IF NOT EXISTS platform_agent_credentials (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    agent_code VARCHAR(255) NOT NULL, credential_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, payload JSON NOT NULL,
    PRIMARY KEY (id), UNIQUE KEY uq_pac_agent_cred (agent_code, credential_id)
);
CREATE TABLE IF NOT EXISTS platform_users (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_pu_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_roles (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_prole_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_market_agents (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    agent_code VARCHAR(255) NOT NULL, status VARCHAR(32) NOT NULL DEFAULT 'draft',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_pma_agent (agent_code)
);
CREATE TABLE IF NOT EXISTS platform_market_reviews (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    agent_code VARCHAR(255) NOT NULL, status VARCHAR(32) NOT NULL DEFAULT 'pending',
    review_type VARCHAR(16) NOT NULL DEFAULT 'publish',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_pmr_agent_type (agent_code, review_type)
);
CREATE TABLE IF NOT EXISTS platform_reviewers (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_prev_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_templates (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_template_categories (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_teams (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    agent_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_pteam_agent (agent_code)
);
CREATE TABLE IF NOT EXISTS platform_team_members (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    agent_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_ptm_agent (agent_code)
);
CREATE TABLE IF NOT EXISTS platform_concurrency_limits (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    agent_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_pcl_agent (agent_code)
);
CREATE TABLE IF NOT EXISTS platform_usage_records (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    agent_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_pur_agent (agent_code), KEY ix_pur_created (created_at)
);
CREATE TABLE IF NOT EXISTS platform_uploads (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_hub_favorites (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_phf_user (user_id)
);
"""


_repository: ProductRepository | None = None


def get_product_repository() -> ProductRepository:
    """按环境变量返回单例仓储。"""
    global _repository
    if _repository is None:
        import os

        backend = os.getenv("BOCOMADP_STORAGE_BACKEND", "mysql").lower()
        _repository = (
            InMemoryProductRepository()
            if backend == "memory"
            else MySqlProductRepository()
        )
    return _repository


def reset_product_repository() -> None:
    """测试用：重置单例。"""
    global _repository
    _repository = None
