"""存量 Agent 数据迁移。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config_mount import install_config, plan_from_agents
from .ids import normalize_agent_code


def build_manage_payloads(
    agent_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """把旧 Agent 记录转成 SDK manage 创建载荷。"""
    payloads: list[dict[str, Any]] = []
    for item in agent_items:
        agent_code = normalize_agent_code(item.get("agent_code") or item.get("id"))
        config_json = {
            key: item[key]
            for key in (
                "memory",
                "context",
                "react_config",
                "context_config",
                "invite_config",
            )
            if key in item and item[key] is not None
        }
        payload: dict[str, Any] = {
            "agent_code": agent_code,
            "agent_name": item.get("name") or agent_code,
            "description": item.get("description") or "",
            "system_prompt": item.get("system_prompt") or "",
            "local_tools": item.get("local_tools")
            or item.get("custom_tools")
            or [],
        }
        if config_json:
            payload["config_json"] = config_json
        if "hitl" in item and item["hitl"] is not None:
            payload["hitl"] = item["hitl"]
        payloads.append(payload)
    return payloads


def migrate_agents(
    input_path: Path,
    sdk_src_dir: Path,
    payloads_path: Path | None = None,
) -> dict[str, Any]:
    """读取旧导出文件，生成 SDK 配置目录与 manage 创建载荷。"""
    data = json.loads(Path(input_path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        agents = data
        skills: list[dict[str, Any]] = []
    elif isinstance(data, dict):
        agents = data.get("agents") or []
        skills = data.get("skills") or []
    else:
        raise ValueError("input must be a list or an object with 'agents'")

    payloads = build_manage_payloads(agents)
    normalized_agents = [
        {**item, "agent_code": item.get("agent_code") or item.get("id")}
        for item in agents
    ]
    plan = plan_from_agents(normalized_agents, skills)
    written = install_config(plan, Path(sdk_src_dir))

    if payloads_path is not None:
        path = Path(payloads_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payloads, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    return {
        "agents": len(payloads),
        "skills": len(skills),
        "written": [str(path) for path in written],
        "payloads_path": str(payloads_path) if payloads_path else None,
    }
