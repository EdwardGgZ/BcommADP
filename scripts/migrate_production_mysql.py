#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生产 MySQL（原平台 agentscope 库）数据迁移到新平台 OceanBase。

设计要点
--------
1. 源库只读：只用 SELECT，不写生产。
2. 目标写入复用平台 ``ProductRepository.insert``：payload 由平台生成，
   与平台读取格式完全一致，避免手写 payload 漂移。
3. 身份映射：``user_id(原) -> userCode(GUWP)`` 由 CSV 提供；映射缺失的行
   不迁移、列入 unmapped 报告，绝不兜底。
4. 幂等：按主键查目标，已存在则跳过（可选 --overwrite 覆盖）。
5. 支持 --dry-run：只读源库并统计，不写目标。

用法
----
  # 干跑（只统计，不写）
  python scripts/migrate_production_mysql.py \
    --source-url mysql+aiomysql://user:pwd@host:3306/agentscope \
    --identity-map scripts/identity_map.csv \
    --dry-run

  # 实际迁移业务表到 bocomadp（目标 DSN 走 BOCOMADP_DB_* 环境变量）
  python scripts/migrate_production_mysql.py \
    --source-url mysql+aiomysql://user:pwd@host:3306/agentscope \
    --identity-map scripts/identity_map.csv

身份映射 CSV 格式（两列，首行为表头）：
  source_user_id,target_user_code
  u1,zhangsan01
  u2,lisi02

依赖：sqlalchemy、aiomysql（源与目标共用，平台已依赖）。
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# 源表 -> 目标平台 domain（ProductRepository.TABLES 的 key）
# 见 bocomadp/products/store.py 的 TABLES / _COLUMNS
DOMAIN_MAP: dict[str, str] = {
    "credentials": "credentials",
    "knowledge_bases": "knowledge_bases",
    "knowledge_documents": "knowledge_documents",
    "mcps": "mcps",
    "skills": "skills",
    "schedules": "schedules",
}

# 源表提升列 -> 目标 record 字段（同名直接映射）
# 其余 payload 字段原样搬运，由平台 _payload() 归集
SOURCE_TABLES = tuple(DOMAIN_MAP) + ("agents", "sessions", "messages", "teams")


@dataclass
class Stats:
    source_rows: int = 0
    migrated: int = 0
    skipped_no_identity: int = 0
    skipped_exists: int = 0
    overwritten: int = 0
    failed: int = 0
    unmapped_ids: set[str] = field(default_factory=set)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_rows": self.source_rows,
            "migrated": self.migrated,
            "skipped_no_identity": self.skipped_no_identity,
            "skipped_exists": self.skipped_exists,
            "overwritten": self.overwritten,
            "failed": self.failed,
            "unmapped_ids": sorted(self.unmapped_ids),
        }


def load_identity_map(path: Path) -> dict[str, str]:
    """读取 user_id -> userCode 映射 CSV。"""
    mapping: dict[str, str] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fields = reader.fieldnames or []
        if "source_user_id" not in fields or "target_user_code" not in fields:
            raise ValueError(
                "身份映射 CSV 必须含 source_user_id,target_user_code 两列"
            )
        for row in reader:
            src = (row.get("source_user_id") or "").strip()
            dst = (row.get("target_user_code") or "").strip()
            if not src or not dst:
                continue
            if src in mapping and mapping[src] != dst:
                raise ValueError(f"身份映射冲突：{src} -> {mapping[src]} / {dst}")
            mapping[src] = dst
    if not mapping:
        raise ValueError("身份映射 CSV 为空")
    return mapping


def _json_load(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return dict(parsed) if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            return {}
    return {}


def _iso(value: Any) -> str:
    """datetime -> ISO 字符串（平台 payload 用字符串时间）。"""
    if value is None:
        return ""
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _agent_code_to_code(agent_id: str) -> str:
    """源 agent_id -> 平台 agent_code。默认原样；冲突时由身份/映射流程处理。"""
    return str(agent_id or "").strip()


class SourceReader:
    """源库只读读取器。"""

    def __init__(self, url: str) -> None:
        self._url = url
        self._engine: Any = None

    async def _get_engine(self) -> Any:
        if self._engine is None:
            from sqlalchemy.ext.asyncio import create_async_engine

            self._engine = create_async_engine(self._url, pool_pre_ping=True)
        return self._engine

    async def fetch_table(self, table: str) -> list[dict[str, Any]]:
        from sqlalchemy import text

        engine = await self._get_engine()
        async with engine.begin() as conn:
            result = await conn.execute(text(f"SELECT * FROM `{table}`"))
            return [dict(row._mapping) for row in result]

    async def close(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()


def _map_credentials(row: dict[str, Any], user_code: str) -> dict[str, Any]:
    """源 credentials 行 -> 平台 record。源 payload 即 {"data": {...}}。"""
    payload = _json_load(row.get("payload"))
    return {
        "id": str(row["id"]),
        "user_id": user_code,
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "payload": payload,
    }


def _map_knowledge_base(row: dict[str, Any], user_code: str) -> dict[str, Any]:
    """源 knowledge_bases -> 平台 record（name/description 等提升到列）。"""
    payload = _json_load(row.get("payload"))
    data = payload.get("data") or {}
    # platform_knowledge_bases 表没有 name 列，且 store._payload() 会把 name
    # 当作"列字段"剔除；为避免名称丢失，显式把它并入 payload。
    extra = {k: v for k, v in payload.items() if k != "data"}
    extra["name"] = data.get("name", "")
    return {
        "id": str(row["id"]),
        "user_id": user_code,
        "description": data.get("description", ""),
        "embedding_model_config": data.get("embedding_model_config") or {},
        "collection_name": data.get("collection_name", ""),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "payload": extra,
    }


def _map_knowledge_document(row: dict[str, Any], user_code: str) -> dict[str, Any]:
    payload = _json_load(row.get("payload"))
    return {
        "id": str(row["id"]),
        "user_id": user_code,
        "knowledge_base_id": str(row.get("knowledge_base_id") or ""),
        "status": str(row.get("status") or "pending"),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "payload": payload,
    }


def _map_mcp(row: dict[str, Any], user_code: str) -> dict[str, Any]:
    payload = _json_load(row.get("payload"))
    return {
        "id": str(row["id"]),
        "user_id": user_code,
        "name": str(row.get("name") or ""),
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "payload": payload,
    }


def _map_skill(row: dict[str, Any], user_code: str) -> dict[str, Any]:
    """源 skills 行 -> 新平台私有技能记录（payload 对齐 SkillService）。

    原平台 SkillRecord 存的是 ``display_name/description/markdown/hub_id`` 等
    字段；新平台私有技能查看与运行期注入读取 ``skill_name/description/
    markdown/files/source``，这里在迁移边界完成字段转换。
    """
    payload = _json_load(row.get("payload"))
    name = str(row.get("name") or payload.get("name") or "").strip()
    markdown = str(payload.get("markdown") or "")
    files = payload.get("files")
    source = str(payload.get("source") or "").strip()
    if not source:
        source = "skillhub" if payload.get("hub_id") else "upload" if markdown else "legacy"
    mapped = {
        "skill_name": str(
            payload.get("skill_name")
            or payload.get("display_name")
            or name
        ).strip(),
        "description": str(payload.get("description") or "").strip(),
        "source": source,
        "markdown": markdown,
        "files": dict(files) if isinstance(files, dict) else {},
    }
    return {
        "id": str(row["id"]),
        "user_id": user_code,
        "name": name,
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "payload": mapped,
    }


def _map_schedule(row: dict[str, Any], user_code: str) -> dict[str, Any]:
    payload = _json_load(row.get("payload"))
    data = payload.get("data") or {}
    return {
        "id": str(row["id"]),
        "user_id": user_code,
        "agent_code": _agent_code_to_code(row.get("agent_id", "")),
        "data": data,
        "created_at": _iso(row.get("created_at")),
        "updated_at": _iso(row.get("updated_at")),
        "payload": {k: v for k, v in payload.items() if k != "data"},
    }


ROW_MAPPERS = {
    "credentials": _map_credentials,
    "knowledge_bases": _map_knowledge_base,
    "knowledge_documents": _map_knowledge_document,
    "mcps": _map_mcp,
    "skills": _map_skill,
    "schedules": _map_schedule,
}


async def migrate_table(
    repo: Any,
    table: str,
    rows: list[dict[str, Any]],
    identity: dict[str, str],
    *,
    dry_run: bool,
    overwrite: bool,
    stats: Stats,
) -> None:
    """迁移单表：源行 -> 平台 record -> ProductRepository.insert。"""
    domain = DOMAIN_MAP[table]
    mapper = ROW_MAPPERS[table]
    for row in rows:
        stats.source_rows += 1
        src_user = str(row.get("user_id") or "").strip()
        user_code = identity.get(src_user)
        if not user_code:
            stats.skipped_no_identity += 1
            stats.unmapped_ids.add(src_user)
            continue
        record = mapper(row, user_code)
        if dry_run:
            stats.migrated += 1
            continue
        existing = await repo.get(domain, record["id"])
        if existing and not overwrite:
            stats.skipped_exists += 1
            continue
        try:
            await repo.insert(domain, record)
            stats.overwritten += 1 if existing else 0
            stats.migrated += 1
        except Exception as exc:  # noqa: BLE001 - 单表失败不中断其余
            stats.failed += 1
            print(
                f"[FAIL] {table}/{record['id']}: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )


async def preflight_tables(
    reader: SourceReader, tables: list[str], identity: dict[str, str]
) -> dict[str, Any]:
    """干跑：统计每表源行数、可迁移行数、未映射 user_id。"""
    report: dict[str, Any] = {}
    for table in tables:
        rows = await reader.fetch_table(table)
        unmapped: set[str] = set()
        mapped = 0
        for row in rows:
            src_user = str(row.get("user_id") or "").strip()
            if src_user in identity:
                mapped += 1
            else:
                unmapped.add(src_user)
        report[table] = {
            "source_rows": len(rows),
            "mappable": mapped,
            "unmapped_user_ids": sorted(unmapped),
        }
    return report


async def run(args: argparse.Namespace) -> int:
    identity = load_identity_map(Path(args.identity_map))
    reader = SourceReader(args.source_url)
    tables = [t.strip() for t in args.tables.split(",") if t.strip()]
    unknown = [t for t in tables if t not in DOMAIN_MAP]
    if unknown:
        raise ValueError(f"不支持迁移的表：{unknown}；可选：{list(DOMAIN_MAP)}")

    try:
        if args.dry_run:
            report = await preflight_tables(reader, tables, identity)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0

        from bocomadp.products.store import get_product_repository

        repo = get_product_repository()
        stats = Stats()
        for table in tables:  # 顺序：知识库须先于文档
            rows = await reader.fetch_table(table)
            await migrate_table(
                repo, table, rows, identity,
                dry_run=False, overwrite=args.overwrite, stats=stats,
            )
            print(f"[{table}] 累计 migrated={stats.migrated} failed={stats.failed}")
        print(json.dumps(stats.as_dict(), ensure_ascii=False, indent=2))
        return 1 if stats.failed else 0
    finally:
        await reader.close()
        # 平台仓储单例的 engine 绑定在当前事件循环；脚本退出前释放，避免
        # aiomysql 连接析构时 "Event loop is closed" 警告。
        from bocomadp.products.store import get_product_repository

        repo = get_product_repository()
        engine = getattr(repo, "_engine", None)
        if engine is not None:
            await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="迁移生产 MySQL 数据到新平台")
    parser.add_argument("--source-url", required=True, help="源 MySQL SQLAlchemy URL（只读账号）")
    parser.add_argument("--identity-map", required=True, help="user_id->userCode 映射 CSV")
    parser.add_argument(
        "--tables",
        default=",".join(DOMAIN_MAP),
        help=f"逗号分隔的源表名（默认全部业务表）：{','.join(DOMAIN_MAP)}",
    )
    parser.add_argument("--dry-run", action="store_true", help="只统计不写入")
    parser.add_argument("--overwrite", action="store_true", help="目标已存在时覆盖（默认跳过）")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
