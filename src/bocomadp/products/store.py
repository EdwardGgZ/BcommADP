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
    "agent_skills": "platform_agent_skills",
    "orchestration_owners": "platform_orchestration_owners",
    "schedules": "platform_schedules",
    "hub_cards": "platform_hub_cards",
    "operation_logs": "platform_operation_logs",
    "agent_credentials": "platform_agent_credentials",
    "users": "platform_users",
    "roles": "platform_roles",
    "market_agents": "platform_market_agents",
    "market_reviews": "platform_market_reviews",
    "reviewers": "platform_reviewers",
    "templates": "platform_templates",
    "template_categories": "platform_template_categories",
    "concurrency_limits": "platform_concurrency_limits",
    "concurrency_settings": "platform_concurrency_settings",
    "session_targets": "platform_session_targets",
    "usage_records": "platform_usage_records",
    "uploads": "platform_uploads",
    "system_prompts": "platform_system_prompts",
    "prompt_templates": "platform_prompt_templates",
    "agent_prompt_bindings": "platform_agent_prompt_bindings",
    "alert_rules": "platform_alert_rules",
    "alert_events": "platform_alert_events",
    "alert_settings": "platform_alert_settings",
}

# 各表实际列（由本模块 _DDL 幂等建表，历史 MySQL init 脚本已移除）。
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
    "agent_skills": (
        "id", "user_id", "agent_code", "skill_code",
        "created_at", "updated_at", "payload",
    ),
    "orchestration_owners": (
        "id", "user_id", "intent_type", "scene_code",
        "created_at", "updated_at", "payload",
    ),
    "schedules": ("id", "user_id", "agent_code", "created_at", "updated_at", "payload"),
    "hub_cards": ("id", "hub_id", "card_type", "created_at", "updated_at", "payload"),
    "operation_logs": ("id", "user_id", "agent_code", "action", "created_at", "payload"),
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
    "concurrency_limits": (
        "id",
        "user_id",
        "target_type",
        "target_code",
        "scene_code",
        "created_at",
        "updated_at",
        "payload",
    ),
    "concurrency_settings": (
        "id",
        "user_id",
        "created_at",
        "updated_at",
        "payload",
    ),
    "session_targets": (
        "id",
        "user_id",
        "session_id",
        "target_type",
        "target_code",
        "created_at",
        "updated_at",
        "payload",
    ),
    "usage_records": ("id", "user_id", "agent_code", "created_at", "updated_at", "payload"),
    "uploads": ("id", "user_id", "created_at", "updated_at", "payload"),
    "system_prompts": ("id", "agent_code", "created_at", "updated_at", "payload"),
    "prompt_templates": ("id", "user_id", "created_at", "updated_at", "payload"),
    "agent_prompt_bindings": (
        "id", "agent_code", "user_id", "created_at", "updated_at", "payload",
    ),
    "alert_rules": ("id", "user_id", "created_at", "updated_at", "payload"),
    "alert_events": ("id", "user_id", "created_at", "updated_at", "payload"),
    "alert_settings": ("id", "user_id", "created_at", "updated_at", "payload"),
}


@runtime_checkable
class ProductRepository(Protocol):
    async def insert(self, domain: str, record: dict[str, Any]) -> dict[str, Any]: ...

    async def get(self, domain: str, record_id: str) -> dict[str, Any] | None: ...

    async def list(
        self, domain: str, *, filters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]: ...

    async def search_users(
        self, keyword: str, *, limit: int = 20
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

    async def search_users(
        self, keyword: str, *, limit: int = 20
    ) -> list[dict[str, Any]]:
        kw = keyword.strip().lower()
        if not kw:
            return []
        async with self._lock:
            records = [
                dict(record)
                for record in self._data.get("users", {}).values()
            ]
        matched: list[dict[str, Any]] = []
        for record in sorted(records, key=lambda r: r.get("user_id", "")):
            payload = record.get("payload") or {}
            haystack = " ".join(
                str(value or "")
                for value in (
                    record.get("user_id"),
                    payload.get("loginName"),
                    payload.get("userName"),
                )
            ).lower()
            if kw in haystack:
                matched.append(record)
                if len(matched) >= limit:
                    break
        return matched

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
        self._init_lock = asyncio.Lock()

    async def initialize(self) -> None:
        async with self._init_lock:
            if self._engine is not None:
                return
            create_async_engine, async_sessionmaker, _ = _require_sqlalchemy()
            engine = create_async_engine(
                self._dsn, echo=False, pool_pre_ping=True, pool_recycle=300
            )
            self._engine = engine
            self._session_factory = async_sessionmaker(
                engine, expire_on_commit=False
            )
            from sqlalchemy import text

            try:
                async with engine.begin() as conn:
                    for statement in _DDL.split(";"):
                        if statement.strip():
                            await conn.execute(text(statement))
                    from .migrations import run_migrations

                    await run_migrations(conn)
            except Exception:
                await engine.dispose()
                self._engine = None
                self._session_factory = None
                raise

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
            "target_type": record.get("target_type", ""),
            "target_code": record.get("target_code", ""),
            # 与 DDL 默认值一致，保证 MySQL 与内存后端读到的归属相同。
            "scene_code": record.get("scene_code") or "unscoped",
            "session_id": record.get("session_id", ""),
            "skill_code": record.get("skill_code", ""),
            "intent_type": record.get("intent_type", ""),
            "knowledge_base_id": record.get("knowledge_base_id", ""),
            "status": record.get("status", "pending"),
            "review_type": record.get("review_type", "publish"),
            "hub_id": record.get("hub_id", ""),
            "card_type": record.get("card_type", ""),
            "action": record.get("action", ""),
            "config_type": record.get("config_type", ""),
            "credential_id": record.get("credential_id", ""),
            "owner_user_code": record.get("owner_user_code", ""),
            "space_code": record.get("space_code", ""),
            "space_name": record.get("space_name", ""),
            "created_at": record.get("created_at", now_iso()),
            "updated_at": record.get("updated_at", now_iso()),
            "payload": _json(_payload(record)),
        }
        allowed = set(_COLUMNS.get(domain, tuple(values)))
        # 所有登记列都显式写入：MySQL 模式下 user_id/session_id 等为 NOT NULL
        # 且无默认值，过滤空串会导致 INSERT 缺列报 1364。
        columns = [k for k in values if k in allowed]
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

    async def search_users(
        self, keyword: str, *, limit: int = 20
    ) -> list[dict[str, Any]]:
        kw = keyword.strip()
        if not kw:
            return []
        await self.initialize()
        table = TABLES["users"]
        sql = (
            f"SELECT * FROM {table} "
            "WHERE user_id LIKE :pattern "
            "OR JSON_UNQUOTE(JSON_EXTRACT(payload, '$.loginName')) LIKE :pattern "
            "OR JSON_UNQUOTE(JSON_EXTRACT(payload, '$.userName')) LIKE :pattern "
            f"ORDER BY user_id LIMIT {int(limit)}"
        )
        async with self._session() as session:
            result = await session.execute(
                self._sql()(sql), {"pattern": f"%{kw}%"}
            )
            return [_from_row(row) for row in result.mappings().all()]

    async def update(
        self, domain: str, record_id: str, changes: dict[str, Any]
    ) -> dict[str, Any] | None:
        current = await self.get(domain, record_id)
        if current is None:
            return None
        if "payload" in changes:
            old_payload = current.get("payload")
            if isinstance(old_payload, dict):
                columns = set(_COLUMNS.get(domain, ()))
                for key in old_payload:
                    if key not in columns:
                        current.pop(key, None)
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
        async with self._init_lock:
            engine, self._engine = self._engine, None
            self._session_factory = None
        if engine is not None:
            await engine.dispose()


def _json(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)


def _payload(record: dict[str, Any]) -> dict[str, Any]:
    """列以外的业务字段进 payload；调用方显式给的 payload 作为主体。"""
    lifted = {
        "id", "user_id", "name", "agent_code", "target_type", "target_code",
        "scene_code", "session_id", "skill_code", "intent_type",
        "knowledge_base_id", "status", "hub_id", "card_type", "action",
        "created_at", "updated_at", "config_type", "credential_id", "review_type",
        "owner_user_code", "space_code", "space_name",
    }
    raw = record.get("payload")
    merged = dict(raw) if isinstance(raw, dict) else {}
    for key, value in record.items():
        if key not in lifted and key != "payload":
            merged[key] = value
    return merged


def _from_row(row: Any) -> dict[str, Any]:
    data = dict(row)
    payload = data.pop("payload", {})
    if isinstance(payload, str):
        import json

        payload = json.loads(payload)
    # 兼容历史上被包装成 {"payload": {...}} 的旧行：读出时解一层。
    if (
        isinstance(payload, dict)
        and set(payload.keys()) == {"payload"}
        and isinstance(payload.get("payload"), dict)
    ):
        payload = payload["payload"]
    for key, value in payload.items():
        data.setdefault(key, value)
    # 保留规范化的 payload 键，使 MySQL 后端与内存后端返回一致的记录结构；
    # 上层既可像 market 那样读平铺字段，也可像 concurrency_config 那样读 payload。
    data["payload"] = payload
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
CREATE TABLE IF NOT EXISTS platform_agent_skills (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL, agent_code VARCHAR(255) NOT NULL,
    skill_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id),
    UNIQUE KEY uq_pas_agent_skill (agent_code, skill_code),
    KEY ix_pas_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_orchestration_owners (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    intent_type VARCHAR(200) NOT NULL, scene_code VARCHAR(100) NOT NULL DEFAULT 'unscoped',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id),
    UNIQUE KEY uq_poo_intent (intent_type), KEY ix_poo_user (user_id),
    KEY ix_poo_scene (scene_code)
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
CREATE TABLE IF NOT EXISTS platform_concurrency_limits (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    target_type VARCHAR(32) NOT NULL DEFAULT 'agent',
    target_code VARCHAR(255) NOT NULL,
    scene_code VARCHAR(100) NOT NULL DEFAULT 'unscoped',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id),
    UNIQUE KEY uq_pcl_target (target_type, target_code),
    KEY ix_pcl_scene (scene_code)
);
CREATE TABLE IF NOT EXISTS platform_concurrency_settings (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_session_targets (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    session_id VARCHAR(255) NOT NULL,
    target_type VARCHAR(32) NOT NULL DEFAULT 'agent',
    target_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id),
    UNIQUE KEY uq_pst_session (session_id)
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
CREATE TABLE IF NOT EXISTS platform_system_prompts (
    id VARCHAR(255) NOT NULL, agent_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_psp_agent (agent_code)
);
CREATE TABLE IF NOT EXISTS platform_prompt_templates (
    id VARCHAR(64) NOT NULL, user_id VARCHAR(255) NOT NULL DEFAULT '',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_agent_prompt_bindings (
    id VARCHAR(100) NOT NULL, agent_code VARCHAR(100) NOT NULL,
    user_id VARCHAR(255) NOT NULL DEFAULT '',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id),
    UNIQUE KEY uq_papb_agent (agent_code)
);
CREATE TABLE IF NOT EXISTS platform_alert_rules (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_alert_events (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id),
    KEY ix_pae_created (created_at), KEY ix_pae_updated (updated_at)
);
CREATE TABLE IF NOT EXISTS platform_alert_settings (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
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


async def close_product_repository() -> None:
    """关停时释放已创建的仓储连接，未创建则不新建。"""
    global _repository
    repo, _repository = _repository, None
    if repo is not None:
        await repo.close()


def reset_product_repository() -> None:
    """测试用：重置单例。"""
    global _repository
    _repository = None
