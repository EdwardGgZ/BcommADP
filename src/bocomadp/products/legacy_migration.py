"""原平台智能体工具白名单与知识库检索配置迁移到新平台。

- 工具白名单：原平台存于 ``{workspace_dir}/_meta/agent_tool_whitelists.json``，
  键为 agent_id、值为工具名列表（中文/英文混合）。迁移时按
  :func:`normalize_tool_name` 归一并拆分为本地工具与 MCP 工具。
- 知识库检索配置：原平台存于 MySQL 表 ``agent_cross_search_configs`` /
  ``agent_cross_search_refs``；本模块只负责把旧表字段解析为平台结构，
  由迁移脚本写入 ``platform_cross_search_configs`` / ``platform_cross_search_refs``。
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .tool_names import normalize_tool_name

LEGACY_LOCAL_ALIASES = frozenset(
    {
        "contact_search",
        "physical_contact_search",
        "raw_request_tool",
        "exchange_rate",
        "interest_rate",
        "vector_search",
        "online_search",
        "personal_search",
        "personal_knowledge_request",
        "get_current_time",
        "echo",
        "read_tool_result",
        "platform_knowledge_search",
        "platform_online_search",
    }
)


def load_tool_whitelists(path: str | Path) -> dict[str, list[str]]:
    """读取原平台工具白名单 JSON（agent_id -> [工具名]）。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("白名单文件必须是 {agent_id: [工具名]} 对象")
    result: dict[str, list[str]] = {}
    for code, names in data.items():
        key = str(code or "").strip()
        if not key or not isinstance(names, list):
            continue
        result[key] = [str(item).strip() for item in names if str(item).strip()]
    return result


def split_whitelist_names(
    names: list[str], local_tool_codes: set[str]
) -> tuple[list[str], list[str]]:
    """把原白名单拆成（本地工具, MCP 工具）并归一历史中文名。"""
    local_tools: list[str] = []
    mcp_tools: list[str] = []
    for raw in names:
        canonical = normalize_tool_name(raw)
        target = local_tools if canonical in local_tool_codes else mcp_tools
        if canonical not in target:
            target.append(canonical)
    return local_tools, mcp_tools


def _string_list(value: Any) -> list[str]:
    """解析旧表 TEXT/JSON 列表字段（原平台以 JSON 字符串存储）。"""
    if isinstance(value, (list, tuple)):
        return [str(item or "").strip() for item in value if str(item or "").strip()]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            return [text]
        if isinstance(parsed, list):
            return [
                str(item or "").strip()
                for item in parsed
                if str(item or "").strip()
            ]
        return [text]
    return []


def parse_legacy_cross_search_config(row: dict[str, Any]) -> dict[str, Any]:
    """把原平台 ``agent_cross_search_configs`` 行转成平台配置字典。"""
    row = row or {}
    text_top_n = row.get("text_top_n")
    vector_top_n = row.get("vector_top_n")
    return {
        "user_code": str(row.get("user_code") or "").strip(),
        "search_type": str(row.get("search_type") or "0").strip() or "0",
        "space_code_list": _string_list(row.get("space_code_list")),
        "team_space_code_list": _string_list(row.get("team_space_code_list")),
        "psnl_space_code_id": str(row.get("psnl_space_code_id") or "").strip(),
        "psnl_category_id_list": _string_list(row.get("psnl_category_id_list")),
        "customized_tag_list": _string_list(row.get("customized_tag_list")),
        "text_top_n": int(text_top_n) if text_top_n is not None else None,
        "vector_top_n": int(vector_top_n) if vector_top_n is not None else None,
    }


_PRIVATE_SKILL_CODE_RE = re.compile(r"^\w[\w-]{0,99}$", re.UNICODE)


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="ignore")
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    return {}


def load_agent_skill_entries(
    rows: list[dict[str, Any]],
) -> dict[str, list[dict[str, str]]]:
    """读取原平台 ``agents_extend`` 行，返回 ``agent_id -> [{type, name}]``。"""
    result: dict[str, list[dict[str, str]]] = {}
    for row in rows or []:
        agent_id = str(row.get("agent_id") or "").strip()
        if not agent_id:
            continue
        payload = _json_object(row.get("payload"))
        raw_entries = payload.get("skills")
        if not isinstance(raw_entries, list):
            continue
        entries: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for raw in raw_entries:
            if not isinstance(raw, dict):
                continue
            kind = str(raw.get("type") or "").strip()
            name = str(raw.get("name") or "").strip()
            if not kind or not name or (kind, name) in seen:
                continue
            seen.add((kind, name))
            entries.append({"type": kind, "name": name})
        if entries:
            result[agent_id] = entries
    return result


def load_legacy_agent_owners(rows: list[dict[str, Any]]) -> dict[str, str]:
    """读取原平台 ``agents`` 行，返回 ``agent_id -> 原平台 user_id``。"""
    owners: dict[str, str] = {}
    for row in rows or []:
        agent_id = str(row.get("id") or row.get("agent_id") or "").strip()
        user_id = str(row.get("user_id") or "").strip()
        if agent_id and user_id:
            owners[agent_id] = user_id
    return owners


def _frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    meta: dict[str, str] = {}
    for line in text[3:end].splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip().strip("\"'")
        if key and value:
            meta[key] = value
    return meta


def _catalog_key(name: str) -> str:
    return str(name or "").strip().lower()


def _register_skill_aliases(
    catalog: dict[str, dict[str, Any]],
    aliases: list[str],
    item: dict[str, Any],
) -> None:
    for alias in aliases:
        key = _catalog_key(alias)
        if key:
            catalog.setdefault(key, item)


def load_skill_directories(root: str | Path) -> list[dict[str, Any]]:
    """扫描原平台技能目录（递归查找 ``SKILL.md``），读取正文与配套文件。"""
    base = Path(root)
    if not base.is_dir():
        raise ValueError(f"技能目录不存在：{base}")
    skills: list[dict[str, Any]] = []
    for skill_md in sorted(base.rglob("SKILL.md")):
        folder = skill_md.parent
        try:
            markdown = skill_md.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        meta = _frontmatter(markdown)
        files: dict[str, bytes] = {}
        for path in sorted(folder.rglob("*")):
            if not path.is_file() or path.name == "SKILL.md":
                continue
            files[path.relative_to(folder).as_posix()] = path.read_bytes()
        skills.append(
            {
                "folder": folder.name,
                "reference": meta.get("name") or folder.name,
                "name": meta.get("name") or folder.name,
                "description": meta.get("description") or "",
                "markdown": markdown,
                "files": files,
            }
        )
    return skills


def load_legacy_skill_records(
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """把原平台 ``skills`` 表行转成技能目录候选（markdown 快照）。"""
    skills: list[dict[str, Any]] = []
    for row in rows or []:
        payload = _json_object(row.get("payload"))
        name = str(row.get("name") or payload.get("name") or "").strip()
        if not name:
            continue
        markdown = str(payload.get("markdown") or "").strip()
        if not markdown:
            continue
        skills.append(
            {
                "folder": "",
                "reference": name,
                "name": str(payload.get("display_name") or payload.get("skill_name") or name),
                "description": str(payload.get("description") or ""),
                "markdown": markdown,
                "files": {},
            }
        )
    return skills


def build_skill_catalog(
    skills_dir: str | Path | None,
    legacy_rows: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """构建按名称索引的技能内容目录；本地目录优先于旧库 markdown 快照。"""
    catalog: dict[str, dict[str, Any]] = {}
    for item in load_skill_directories(skills_dir) if skills_dir else []:
        aliases = [item["reference"], item["folder"], item["name"]]
        _register_skill_aliases(catalog, aliases, item)
    for item in load_legacy_skill_records(legacy_rows or []):
        aliases = [item["reference"], item["name"], item["folder"]]
        _register_skill_aliases(catalog, aliases, item)
    return catalog


def resolve_skill_catalog_entry(
    catalog: dict[str, dict[str, Any]], name: str
) -> dict[str, Any] | None:
    """按技能引用（完整名/冒号后名/frontmatter 名）查目录。"""
    raw = str(name or "").strip()
    if not raw:
        return None
    candidates = [raw]
    if ":" in raw:
        suffix = raw.split(":", 1)[1].strip()
        if suffix:
            candidates.append(suffix)
    for candidate in candidates:
        item = catalog.get(_catalog_key(candidate))
        if item is not None:
            return item
    return None


def skill_code_from_name(name: str) -> str:
    """把原平台技能名规范为平台私有技能编码（保留中文，非法字符替换/哈希）。"""
    text = str(name or "").strip()
    if ":" in text:
        text = text.split(":", 1)[1].strip()
    if not text:
        return ""
    cleaned = re.sub(r"[^\w-]+", "-", text, flags=re.UNICODE).strip("-")
    cleaned = cleaned[:100]
    if cleaned and _PRIVATE_SKILL_CODE_RE.fullmatch(cleaned):
        return cleaned
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]
    return f"legacy-{digest}"


def split_skill_reference(name: str) -> str:
    """取技能引用的可展示/可匹配名（skillhub 去掉 namespace 前缀）。"""
    text = str(name or "").strip()
    if ":" in text:
        return text.split(":", 1)[1].strip() or text
    return text


__all__ = [
    "LEGACY_LOCAL_ALIASES",
    "build_skill_catalog",
    "load_agent_skill_entries",
    "load_legacy_agent_owners",
    "load_legacy_skill_records",
    "load_skill_directories",
    "load_tool_whitelists",
    "parse_legacy_cross_search_config",
    "resolve_skill_catalog_entry",
    "skill_code_from_name",
    "split_skill_reference",
    "split_whitelist_names",
]
