"""原平台智能体工具白名单与知识库检索配置迁移到新平台。

- 工具白名单：原平台存于 ``{workspace_dir}/_meta/agent_tool_whitelists.json``，
  键为 agent_id、值为工具名列表（中文/英文混合）。迁移时按
  :func:`normalize_tool_name` 归一并拆分为本地工具与 MCP 工具。
- 知识库检索配置：原平台存于 MySQL 表 ``agent_cross_search_configs`` /
  ``agent_cross_search_refs``；迁移为 SDK ``agent.config.knowledge``
  （``KnowledgeAgentPolicy`` 字段）。
"""
from __future__ import annotations

import json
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


def build_knowledge_policy(
    config: dict[str, Any] | None,
    refs: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """旧跨知识搜索配置 + 引用空间 → SDK ``config.knowledge`` 块。"""
    config = config or {}
    spaces: list[str] = []
    for key in ("space_code_list", "team_space_code_list"):
        raw = config.get(key)
        for item in raw if isinstance(raw, (list, tuple)) else []:
            code = str(item or "").strip()
            if code and code not in spaces:
                spaces.append(code)
    for ref in refs or []:
        code = str(ref.get("space_code") or "").strip()
        if code and code not in spaces:
            spaces.append(code)
    if not spaces:
        return None
    policy: dict[str, Any] = {"enabled": True, "space_codes": spaces}
    user_code = str(config.get("user_code") or "").strip()
    if user_code:
        policy["user_code"] = user_code
    search_type = str(config.get("search_type") or "").strip()
    if search_type in ("0", "1", "2"):
        policy["search_type"] = search_type
    for key in ("text_top_n", "vector_top_n"):
        value = config.get(key)
        if isinstance(value, int) and value > 0:
            policy[key] = value
    return policy


def merge_knowledge_policy(
    existing: dict[str, Any] | None, incoming: dict[str, Any]
) -> dict[str, Any]:
    """把迁移得到的 knowledge 块与现配置合并（空间码取并集）。"""
    merged = dict(existing or {})
    space_codes = list(merged.get("space_codes") or [])
    for code in incoming.get("space_codes") or []:
        if code not in space_codes:
            space_codes.append(code)
    merged.update(incoming)
    if space_codes:
        merged["space_codes"] = space_codes
    merged["enabled"] = True
    return merged


__all__ = [
    "LEGACY_LOCAL_ALIASES",
    "build_knowledge_policy",
    "load_tool_whitelists",
    "merge_knowledge_policy",
    "split_whitelist_names",
]
