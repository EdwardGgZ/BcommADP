#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把原平台的工具白名单、知识库检索配置与技能绑定迁移到新平台。

原平台资产：
- 工具白名单：``{workspace_dir}/_meta/agent_tool_whitelists.json``；
- 知识检索配置：源 MySQL 库的 ``agent_cross_search_configs`` /
  ``agent_cross_search_refs`` 两张表；
- 技能绑定：源 MySQL 库的 ``agents_extend``（智能体已装技能清单），
  技能内容来自旧 ``skills`` 表的 SKILL.md 快照与 ``--skills-dir`` 导出的
  旧工作区技能目录。

迁移目标：
- 本地工具绑定写入 ``agent.local_tools``（中文名自动归一为 ASCII 工具名）；
- MCP 工具绑定走 profile ``tools``（只保留新平台已存在的 MCP）；
- 知识检索配置写入平台 ``platform_cross_search_configs``，引用空间写入
  ``platform_cross_search_refs``（与原平台一致，不写 SDK knowledge policy）；
- 公共技能写入 profile ``skills``；自定义技能落 ``platform_skills``，
  绑定关系写 ``platform_agent_skills``。

用法：
  # 干跑（只打印计划，不写 SDK）
  python scripts/migrate_legacy_agent_settings.py \
    --whitelist-file /path/to/agent_tool_whitelists.json \
    --source-url 'mysql+aiomysql://.../agentscope' \
    --skills-dir /path/to/exported/skills \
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
    build_skill_catalog,
    load_agent_skill_entries,
    load_legacy_agent_owners,
    load_tool_whitelists,
    parse_legacy_cross_search_config,
    resolve_skill_catalog_entry,
    skill_code_from_name,
    split_skill_reference,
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


_SOURCE_TABLES = (
    "agent_cross_search_configs",
    "agent_cross_search_refs",
    "agents",
    "agents_extend",
    "skills",
)


async def _load_source_tables(source_url: str) -> dict[str, list[dict[str, Any]]]:
    import pymysql
    from urllib.parse import urlparse

    raw = source_url.replace("mysql+aiomysql://", "mysql://").replace(
        "mysql+pymysql://", "mysql://"
    )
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
    result: dict[str, list[dict[str, Any]]] = {table: [] for table in _SOURCE_TABLES}
    try:
        with conn.cursor() as cur:
            for table in _SOURCE_TABLES:
                cur.execute("SHOW TABLES LIKE %s", (table,))
                if not cur.fetchone():
                    continue
                cur.execute(f"SELECT * FROM `{table}`")
                result[table] = [dict(row) for row in cur.fetchall()]
        return result
    finally:
        conn.close()


def _public_skill_codes(catalog: Any) -> set[str]:
    items = catalog.get("items") if isinstance(catalog, dict) else []
    return {
        str(item.get("skillCode") or item.get("skill_code") or "")
        for item in (items or [])
        if isinstance(item, dict)
    } - {""}


def _profile_skill_codes(profile: dict[str, Any]) -> list[str]:
    codes: list[str] = []
    for item in profile.get("skills") or []:
        if isinstance(item, dict):
            code = str(item.get("skill_code") or item.get("skillCode") or "").strip()
        else:
            code = str(item or "").strip()
        if code and code not in codes:
            codes.append(code)
    return codes


async def run(args: argparse.Namespace) -> dict[str, Any]:
    from bocomadp import AgentService, ManageClient, SdkAdapterSettings, SkillService
    from bocomadp.ids import normalize_agent_code
    from bocomadp.products.store import get_product_repository, new_id, now_iso
    from bocomadp.products.tool_names import normalize_tool_name

    identity = _load_identity_map(Path(args.identity_map)) if args.identity_map else {}
    whitelists = (
        load_tool_whitelists(args.whitelist_file)
        if args.whitelist_file
        else {}
    )
    source = (
        await _load_source_tables(args.source_url)
        if args.source_url
        else {table: [] for table in _SOURCE_TABLES}
    )
    configs = source["agent_cross_search_configs"]
    refs = source["agent_cross_search_refs"]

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
    public_skill_codes = _public_skill_codes(
        await client.list_resources("skills", limit=500)
    )

    old_owners = load_legacy_agent_owners(source["agents"])

    async def _owner_for(raw_agent: str, agent_code: str) -> str:
        old_owner = old_owners.get(raw_agent) or old_owners.get(agent_code) or ""
        mapped = identity.get(old_owner, "") if old_owner else ""
        if mapped:
            return mapped
        try:
            agent = await service.get_agent(agent_code)
        except Exception:  # noqa: BLE001 - 目标尚未导入时回退旧表归属
            return ""
        return str(agent.get("created_by") or "").strip()

    def _plan_for(code: str) -> dict[str, Any]:
        return plan.setdefault(
            code,
            {
                "local_tools": [],
                "tools": [],
                "knowledge_config": None,
                "knowledge_refs": [],
                "knowledge_owner": "",
                "private_skill_bindings": [],
                "public_skills": [],
            },
        )

    # 按 agent_code 汇总工具配置
    plan: dict[str, dict[str, Any]] = {}
    for raw_code, names in whitelists.items():
        code = normalize_agent_code(raw_code)
        local_tools, mcp_tools = split_whitelist_names(names, local_codes)
        entry = _plan_for(code)
        entry["local_tools"] = local_tools
        entry["tools"] = [name for name in mcp_tools if name in mcp_codes]

    # 按 agent_code 汇总原平台知识配置与引用空间（写入平台表，不写入 SDK policy）
    configs_by_agent: dict[str, list[dict[str, Any]]] = {}
    for row in configs:
        raw_agent = str(row.get("agent_id") or "").strip()
        if raw_agent:
            configs_by_agent.setdefault(raw_agent, []).append(row)
    refs_by_agent: dict[str, list[dict[str, Any]]] = {}
    for row in refs:
        raw_agent = str(row.get("agent_id") or "").strip()
        if raw_agent:
            refs_by_agent.setdefault(raw_agent, []).append(row)
    knowledge_unmapped: list[dict[str, Any]] = []
    for raw_agent in sorted({*configs_by_agent, *refs_by_agent}):
        try:
            code = normalize_agent_code(raw_agent)
        except Exception as exc:  # noqa: BLE001
            knowledge_unmapped.append({"agent_id": raw_agent, "reason": str(exc)})
            continue
        rows = configs_by_agent.get(raw_agent) or [{}]
        owner = ""
        for row in rows:
            source_user = str(row.get("user_id") or "").strip()
            owner = identity.get(source_user, "") if source_user else ""
            if not owner:
                owner = await _owner_for(raw_agent, code)
            if owner:
                break
        if not owner:
            knowledge_unmapped.append(
                {"agent_id": raw_agent, "agent_code": code, "reason": "owner unmapped"}
            )
            continue
        config_row = (configs_by_agent.get(raw_agent) or [None])[0]
        entry = _plan_for(code)
        entry["knowledge_owner"] = owner
        if config_row is not None:
            entry["knowledge_config"] = parse_legacy_cross_search_config(config_row)
        agent_refs = [
            {
                "owner_user_code": str(ref.get("owner_user_code") or "").strip(),
                "space_code": str(ref.get("space_code") or "").strip(),
                "space_name": str(
                    ref.get("space_name") or ref.get("space_code") or ""
                ).strip(),
            }
            for ref in (refs_by_agent.get(raw_agent) or [])
            if str(ref.get("owner_user_code") or "").strip()
            and str(ref.get("space_code") or "").strip()
        ]
        entry["knowledge_refs"] = agent_refs
        if entry["knowledge_config"] is not None or agent_refs:
            if "cross_search" not in entry["local_tools"]:
                entry["local_tools"].append("cross_search")

    skill_catalog = build_skill_catalog(args.skills_dir, source["skills"])
    agent_entries = load_agent_skill_entries(source["agents_extend"])
    private_skills: dict[tuple[str, str], dict[str, Any]] = {}
    skill_report: dict[str, Any] = {
        "planned": [],
        "created": [],
        "existing": [],
        "conflicts": [],
        "missing": [],
        "unmapped_agents": [],
    }

    def _skill_summary(
        planned: dict[str, Any], **extra: Any
    ) -> dict[str, Any]:
        return {
            "owner": planned["owner"],
            "skill_code": planned["skill_code"],
            "skill_name": planned["skill_name"],
            "source": planned["source"],
            "markdown_chars": len(planned["markdown"]),
            "file_count": len(planned["files"]),
            **extra,
        }

    for raw_agent, entries in sorted(agent_entries.items()):
        try:
            agent_code = normalize_agent_code(raw_agent)
        except Exception as exc:  # noqa: BLE001 - 非法历史编号进入报告
            skill_report["unmapped_agents"].append(
                {"agent_id": raw_agent, "reason": str(exc)}
            )
            continue
        owner = await _owner_for(raw_agent, agent_code)
        if not owner:
            skill_report["unmapped_agents"].append(
                {
                    "agent_id": raw_agent,
                    "agent_code": agent_code,
                    "reason": "owner unmapped",
                }
            )
            continue
        entry_plan = _plan_for(agent_code)
        seen_skill_codes: set[str] = set()
        for entry in entries:
            entry_name = entry["name"]
            suffix = split_skill_reference(entry_name)
            public_code = next(
                (
                    code
                    for code in (entry_name, suffix)
                    if code in public_skill_codes
                ),
                "",
            )
            if public_code:
                if public_code not in entry_plan["public_skills"]:
                    entry_plan["public_skills"].append(public_code)
                continue
            content = resolve_skill_catalog_entry(skill_catalog, entry_name)
            if content is None:
                skill_report["missing"].append(
                    {
                        "agent_code": agent_code,
                        "owner": owner,
                        "type": entry["type"],
                        "name": entry_name,
                        "reason": "content not found",
                    }
                )
                continue
            skill_code = skill_code_from_name(suffix) or skill_code_from_name(
                entry_name
            )
            if not skill_code:
                skill_report["missing"].append(
                    {
                        "agent_code": agent_code,
                        "owner": owner,
                        "type": entry["type"],
                        "name": entry_name,
                        "reason": "invalid skill code",
                    }
                )
                continue
            if skill_code in seen_skill_codes:
                continue
            seen_skill_codes.add(skill_code)
            source_kind = (
                "skillhub"
                if entry["type"] == "skillhub"
                else "upload"
                if entry["type"] == "uploaded"
                else "legacy"
            )
            planned = {
                "owner": owner,
                "skill_code": skill_code,
                "skill_name": str(content.get("name") or suffix or skill_code),
                "description": str(content.get("description") or ""),
                "markdown": str(content.get("markdown") or ""),
                "files": dict(content.get("files") or {}),
                "source": source_kind,
                "agent_code": agent_code,
            }
            key = (owner, skill_code)
            existing_plan = private_skills.get(key)
            if existing_plan is not None and (
                existing_plan["markdown"] != planned["markdown"]
                or existing_plan["files"] != planned["files"]
            ):
                skill_report["conflicts"].append(
                    _skill_summary(
                        planned,
                        agent_code=agent_code,
                        reason="同名技能内容不一致",
                    )
                )
                continue
            private_skills[key] = planned
            binding = {"owner": owner, "skill_code": skill_code}
            if binding not in entry_plan["private_skill_bindings"]:
                entry_plan["private_skill_bindings"].append(binding)

    report: dict[str, Any] = {
        "agents": {},
        "applied": bool(args.apply),
        "skills": skill_report,
        "knowledge_unmapped": knowledge_unmapped,
    }
    available_skill_keys: set[tuple[str, str]] = set()
    if args.apply:
        repo = get_product_repository()
        skill_service = SkillService(client, repository=repo)
        for planned in private_skills.values():
            key = (planned["owner"], planned["skill_code"])
            existing = await repo.list(
                "skills",
                filters={
                    "user_id": planned["owner"],
                    "name": planned["skill_code"],
                },
            )
            if existing:
                available_skill_keys.add(key)
                skill_report["existing"].append(_skill_summary(planned))
                continue
            try:
                await skill_service.create_private_skill(
                    planned["owner"],
                    planned["skill_code"],
                    skill_name=planned["skill_name"],
                    description=planned["description"],
                    markdown=planned["markdown"],
                    files=planned["files"],
                    source=planned["source"],
                )
                available_skill_keys.add(key)
                skill_report["created"].append(_skill_summary(planned))
            except Exception as exc:  # noqa: BLE001 - 单个技能失败不阻断其余迁移
                skill_report["conflicts"].append(
                    _skill_summary(planned, reason=f"create failed: {exc}")
                )
    else:
        for planned in private_skills.values():
            skill_report["planned"].append(
                _skill_summary(planned, agent_code=planned["agent_code"])
            )

    for code, entry in sorted(plan.items()):
        item_report: dict[str, Any] = {
            "local_tools": [],
            "tools": [],
            "knowledge_config": False,
            "knowledge_refs": 0,
            "private_skills": [],
            "public_skills": [],
        }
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
        item_report["knowledge_config"] = entry.get("knowledge_config") is not None
        item_report["knowledge_refs"] = len(entry.get("knowledge_refs") or [])
        current_skills = _profile_skill_codes(profile)
        new_skills = list(current_skills)
        for skill_code in entry.get("public_skills") or []:
            if skill_code not in new_skills:
                new_skills.append(skill_code)
        item_report["public_skills"] = [
            code_ for code_ in new_skills if code_ not in current_skills
        ]
        item_report["private_skills"] = [
            binding["skill_code"]
            for binding in entry.get("private_skill_bindings") or []
        ]
        if args.apply:
            changed = False
            if new_local != current_local:
                await service.update_agent(code, {"local_tools": new_local})
                changed = True
            payload: dict[str, Any] = {}
            if new_tools != current_tools:
                payload["tools"] = new_tools
            if new_skills != current_skills:
                payload["skills"] = new_skills
            if payload:
                await service.update_profile(code, payload)
                changed = True
            repo = get_product_repository()
            if entry.get("knowledge_config") is not None:
                from bocomadp.products.cross_search import save_agent_config

                await save_agent_config(
                    code,
                    entry["knowledge_owner"],
                    entry["knowledge_config"],
                )
                changed = True
            if entry.get("knowledge_refs"):
                from bocomadp.products.cross_search import sync_agent_refs

                await sync_agent_refs(
                    code, entry["knowledge_owner"], entry["knowledge_refs"]
                )
                changed = True
            for binding in entry.get("private_skill_bindings") or []:
                owner = binding["owner"]
                skill_code = binding["skill_code"]
                key = (owner, skill_code)
                if key not in available_skill_keys:
                    continue
                existing_bindings = await repo.list(
                    "agent_skills",
                    filters={"agent_code": code, "skill_code": skill_code},
                )
                if existing_bindings:
                    if existing_bindings[0].get("user_id") == owner:
                        continue
                    skill_report["conflicts"].append(
                        {
                            "owner": owner,
                            "skill_code": skill_code,
                            "agent_code": code,
                            "reason": "绑定已归属其他用户",
                        }
                    )
                    continue
                timestamp = now_iso()
                await repo.insert(
                    "agent_skills",
                    {
                        "id": new_id(),
                        "user_id": owner,
                        "agent_code": code,
                        "skill_code": skill_code,
                        "payload": {},
                        "created_at": timestamp,
                        "updated_at": timestamp,
                    },
                )
                changed = True
            if changed:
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
    parser.add_argument(
        "--source-url",
        help="原平台 MySQL DSN（读取知识检索配置、agents_extend 与 skills）",
    )
    parser.add_argument(
        "--skills-dir",
        help="原平台工作区技能目录导出（递归查找 SKILL.md，优先于旧库快照）",
    )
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
    if args.skills_dir and not args.source_url:
        parser.error("--skills-dir 需配合 --source-url 读取 agents_extend 绑定")
    if args.dry_run:
        args.apply = False
    report = asyncio.run(run(args))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
