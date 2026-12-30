"""部署参数驱动的 MCP 配置渲染。

静态业务 MCP 直接声明在 ``runtime/agent_configs/tool/mcp/*.json``；
依赖环境地址或凭证的 MCP（``euvd-memory``、``amap``）由本模块在启动期
按 ``app_env``（``microapp_config_*.py``）与平台环境变量渲染成同目录的
``_env_mcps.json``，再经 SDK 的 ``CONFIG_SEED_FROM_FILES`` 灌入
``tool_config`` 表。环境变量未配置时不生成任何条目，避免把凭证或不可用
地址写进仓库。

``euvd-memory`` 的请求期动态头复用 SDK 原生网关契约：``guwp-token`` 写
``__GUWP_TOKEN_DYNAMIC__`` 占位符，``build_request_toolkit`` 在每次请求时
换成真实令牌并附加 ``session-id`` / ``agent-id``，无需改动 SDK whl。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping

from bocomagent.manage.parsers import configs_dir

ENV_MCP_FILENAME = "_env_mcps.json"
GUWP_TOKEN_PLACEHOLDER = "__GUWP_TOKEN_DYNAMIC__"
DEFAULT_MEMORY_PROTOCOL_VERSION = "2025-03-26"
DEFAULT_MEMORY_TIMEOUT_SECONDS = 30.0


def _timeout_seconds(raw: str) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_MEMORY_TIMEOUT_SECONDS
    return value if value > 0 else DEFAULT_MEMORY_TIMEOUT_SECONDS


def build_env_mcp_servers(env: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    """按部署参数构造环境相关的 MCP 条目（未配置的服务不产出）。"""
    servers: dict[str, dict[str, Any]] = {}

    memory_url = (env.get("MEMORY_MCP_URL") or "").strip()
    memory_agent_key = (env.get("MEMORY_MCP_AGENT_KEY") or "").strip()
    if memory_url and memory_agent_key:
        servers["euvd-memory"] = {
            "type": "streamableHttp",
            "name": "行内记忆",
            "description": "行内记忆平台 MCP（检索与提取共用同一入口）",
            "isActive": True,
            "baseUrl": memory_url,
            "timeout": _timeout_seconds(env.get("MEMORY_MCP_TIMEOUT_SECONDS", "")),
            "headers": {
                "agent-key": memory_agent_key,
                "mcp-protocol-version": (
                    env.get("MEMORY_MCP_PROTOCOL_VERSION") or ""
                ).strip() or DEFAULT_MEMORY_PROTOCOL_VERSION,
                "guwp-token": GUWP_TOKEN_PLACEHOLDER,
            },
        }

    amap_key = (env.get("AMAP_API_KEY") or "").strip()
    if amap_key:
        servers["amap"] = {
            "type": "streamableHttp",
            "name": "高德地图",
            "description": "高德地图 MCP（无状态 HTTP）",
            "isActive": True,
            "baseUrl": f"https://mcp.amap.com/mcp?key={amap_key}",
        }

    return servers


def runtime_env() -> dict[str, str]:
    """合并宿主 ``app_env`` 与进程环境变量；进程环境变量优先。"""
    from bocomagent.common.config_source import app_env_values

    values = {str(key): str(value) for key, value in app_env_values().items()}
    values.update(
        {str(key): str(value) for key, value in os.environ.items()}
    )
    return values


def env_mcp_config_path(root: Path | None = None) -> Path:
    """返回渲染目标 ``<agent_configs>/tool/mcp/_env_mcps.json``。"""
    base = root or configs_dir()
    return base / "tool" / "mcp" / ENV_MCP_FILENAME


def render_env_mcps(
    env: Mapping[str, str] | None = None,
    root: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """落地环境相关 MCP 配置；无条目时清理旧文件保证幂等。"""
    servers = build_env_mcp_servers(env if env is not None else runtime_env())
    path = env_mcp_config_path(root)
    if not servers:
        path.unlink(missing_ok=True)
        return servers

    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"mcpServers": servers}, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".env_mcps-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return servers
