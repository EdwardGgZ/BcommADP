"""配置挂载计划的数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ConfigMountPlan:
    """需要写入 SDK 配置目录的最小配置集合。"""

    agents: list[dict[str, Any]] = field(default_factory=list)
    skills: list[dict[str, Any]] = field(default_factory=list)
    middlewares: dict[str, Any] | None = None
    exposed_agents: list[dict[str, Any]] = field(default_factory=list)
    env_overrides: dict[str, str] = field(default_factory=dict)


def agent_item_to_sdk_config(item: dict[str, Any]) -> dict[str, Any]:
    """平台 Agent 记录转 SDK agents.yml 条目。"""
    config: dict[str, Any] = {
        "name": item.get("agent_code"),
        "description": item.get("description") or item.get("name") or "",
        "system_prompt": item.get("system_prompt") or "",
        "skills": item.get("skills") or [],
        "mcp_tools": item.get("mcp_tools") or [],
        "custom_tools": item.get("custom_tools")
        or item.get("local_tools")
        or [],
    }
    # SDK 文件模式只认顶层五块；config_json 是平台/DB 模式下的同一组配置，
    # 展开成顶层键，避免写出 SDK 不读的嵌套 config_json。
    config_blocks = ("memory", "context", "workspace", "knowledge", "telemetry")
    for key in config_blocks:
        value = (item.get("config_json") or {}).get(key)
        if value is None:
            value = item.get(key)
        if value is not None:
            config[key] = value
    if item.get("hitl") is not None:
        config["hitl"] = item["hitl"]
    for key in ("model_name", "scene_code"):
        if item.get(key):
            config[key] = item[key]
    return config


def plan_from_agents(
    agent_items: list[dict[str, Any]],
    skill_items: list[dict[str, Any]] | None = None,
) -> ConfigMountPlan:
    """从平台 Agent / Skill 列表生成挂载计划。"""
    return ConfigMountPlan(
        agents=[agent_item_to_sdk_config(item) for item in agent_items],
        skills=list(skill_items or []),
    )
