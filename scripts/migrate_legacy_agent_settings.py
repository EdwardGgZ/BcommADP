#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把原平台的工具白名单与知识库检索配置迁移到新平台 SDK 智能体。

原平台资产：
- 工具白名单：``{workspace_dir}/_meta/agent_tool_whitelists.json``；
- 知识检索配置：源 MySQL 库的 ``agent_cross_search_configs`` /
  ``agent_cross_search_refs`` 两张表。

迁移目标：
- 本地工具绑定的 ``agent.local_tools``（中文名自动归一为 ASCII 工具名）；
- MCP 工具绑定走 profile ``tools``（只保留新平台已存在的 MCP）；
- 知识检索配置写入 SDK ``agent.config.knowledge``（``space_codes`` 等）。

用法：
  # 干跑（只打印计划，不写 SDK）
  python scripts/migrate_legacy_agent_settings.py \
    --whitelist-file /path/to/agent_tool_whitelists.json \
    --source-url 'mysql+aiomysql://.../agentscope' \
    --identity-map scripts/identity_map.csv --dry-run

  # 实际应用（通过新平台 manage API 写 SDK，触发热更新）
  python scripts/migrate_legacy_agent_settings.py ... --apply
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bocomadp.products.legacy_migration import (  # noqa: E402
    build_knowledge_policy,
    load_tool_whitelists,
    merge_knowledge_policy,
    split_whitelist_names,
)


def _load_identity_map(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    mapping: dict[str, str] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            src = (row.get("source_user_id") or "").strip()
            dst = (row.get("target_user_code") or "").strip()
            if src and dst:
                mapping[src] = dst
    return mapping


async def _load_source_tables(source_url: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    import pymysql
    from urllib.parse import urlparse

    raw = source_url.replace("mysql+aiomysql://", "mysql://")
    parsed = urlparse(raw)
    conn = pymysql.connect(
        host=parsed.hostname or "127.0.0.1",
        port=parsed.port or 3306,
        user=parsed.username or "root",
        password=parsed.password or "",
        database=(parsed.path or "/").lstrip("/") or "agentscope",
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
    )
    try:
        configs: list[dict[str, Any]] = []
        refs: list[dict[str, Any]] = []
        with conn.cursor() as cur:
            for table in ("agent_cross_search_configs", "agent_cross_search_refs"):
                cur.execute("SHOW TABLES LIKE %s", (table,))
                if not cur.fetchone():
                    continue
                cur.execute(f"SELECT * FROM `{table}`")
                rows = [dict(row) for row in cur.fetchall()]
                if table.endswith("_configs"):
                    configs = rows
                else:
                    refs = rows
        return configs, refs
    finally:
        conn.close()


async def run(args: argparse.Namespace) -> dict[str, Any]:
    from bocomadp import AgentService, ManageClient, SdkAdapterSettings
    from bocomadp.ids import normalize_agent_code
    from bocomadp.products.tool_names import normalize_tool_name

    identity = _load_identity_map(Path(args.identity_map)) if args.identity_map else {}
    whitelists = (
        load_tool_whitelists(args.whitelist_file)
        if args.whitelist_file
        else {}
    )
    configs: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    if args.source_url:
        configs, refs = await _load_source_tables(args.source_url)

    settings = SdkAdapterSettings(base_url=args.sdk_base_url)
    client = ManageClient(settings)
    service = AgentService(client)
    local_catalog = await client.list_local_tools()
    local_codes = {
        str(item.get("toolCode") or item.get("tool_code") or "")
        for item in (local_catalog.get("items") or [])
        if isinstance(item, dict)
    }
    mcp_catalog = await client.list_resources("tools", limit=500)
    mcp_codes = {
        str(item.get("toolCode") or item.get("tool_code") or "")
        for item in (mcp_catalog.get("items") or [])
        if isinstance(item, dict)
    }

    # 按 agent_code 汇总工具与知识配置
    plan: dict[str, dict[str, Any]] = {}
    for raw_code, names in whitelists.items():
        code = normalize_agent_code(raw_code)
        local_tools, mcp_tools = split_whitelist_names(names, local_codes)
        entry = plan.setdefault(code, {"local_tools": [], "tools": []})
        entry["local_tools"] = local_tools
        entry["tools"] = [name for name in mcp_tools if name in mcp_codes]

    for row in configs:
        raw_agent = str(row.get("agent_id") or "").strip()
        if not raw_agent:
            continue
        code = normalize_agent_code(raw_agent)
        source_user = str(row.get("user_id") or "").strip()
        mapped_user = identity.get(source_user, source_user)
        agent_refs = [
            ref for ref in refs
            if str(ref.get("agent_id") or "").strip() == raw_agent
            and identity.get(str(ref.get("user_id") or "").strip(), str(ref.get("user_id") or "").strip())
            == mapped_user
        ]
        policy = build_knowledge_policy(row, agent_refs)
        if policy:
            plan.setdefault(code, {"local_tools": [], "tools": []})["knowledge"] = policy

    report: dict[str, Any] = {"agents": {}, "applied": bool(args.apply)}
    for code, entry in sorted(plan.items()):
        item_report: dict[str, Any] = {"local_tools": [], "tools": [], "knowledge": False}
        try:
            profile = await service.get_profile(code)
        except Exception as exc:  # noqa: BLE001 - 目标不存在/不可达记录后继续
            report["agents"][code] = {"error": str(exc)}
            continue
        current_local = list((profile.get("agent") or {}).get("local_tools") or [])
        current_tools = [
            item if isinstance(item, str) else str(item.get("tool_code") or "")
            for item in (profile.get("tools") or [])
        ]
        new_local = list(current_local)
        for name in entry.get("local_tools") or []:
            if name not in new_local:
                new_local.append(name)
        new_tools = list(current_tools)
        for name in entry.get("tools") or []:
            if name and name not in new_tools:
                new_tools.append(name)
        item_report["local_tools"] = [n for n in new_local if n not in current_local]
        item_report["tools"] = [n for n in new_tools if n not in current_tools]
        knowledge = entry.get("knowledge")
        existing_config = profile.get("config") or {}
        merged_knowledge = None
        if knowledge:
            merged_knowledge = merge_knowledge_policy(
                existing_config.get("knowledge"), knowledge
            )
            item_report["knowledge"] = True
        if args.apply:
            if new_local != current_local:
                await service.update_agent(code, {"local_tools": new_local})
            payload: dict[str, Any] = {}
            if new_tools != current_tools:
                payload["tools"] = new_tools
            if merged_knowledge is not None:
                payload["config"] = {"knowledge": merged_knowledge}
            if payload:
                await service.update_profile(code, payload)
            try:
                from bocomadp.versions.service import record_agent_version

                await record_agent_version(code)
            except Exception:  # noqa: BLE001 - 版本补记失败仅告警
                item_report["version_warning"] = "record version failed"
        report["agents"][code] = item_report
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="迁移原平台工具白名单与知识配置")
    parser.add_argument("--whitelist-file", help="原平台 agent_tool_whitelists.json")
    parser.add_argument("--source-url", help="原平台 MySQL DSN（读取跨知识搜索配置）")
    parser.add_argument("--identity-map", help="user_id -> userCode CSV")
    parser.add_argument(
        "--sdk-base-url",
        default="http://127.0.0.1:8012",
        help="新平台 SDK 基地址（默认取本地平台）",
    )
    parser.add_argument("--apply", action="store_true", help="实际写入（默认干跑）")
    parser.add_argument("--dry-run", action="store_true", help="仅输出计划")
    args = parser.parse_args()
    if not args.whitelist_file and not args.source_url:
        parser.error("至少提供 --whitelist-file 或 --source-url 之一")
    if args.dry_run:
        args.apply = False
    report = asyncio.run(run(args))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
