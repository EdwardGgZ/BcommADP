"""工具/连接器权限管理：查看并设置哪些智能体可以使用指定工具或 MCP。"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from ..config import SdkAdapterSettings
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError
from .identity import current_user, is_reviewer, platform_router
from .tool_names import TOOL_DISPLAY_NAMES, normalize_tool_name

logger = logging.getLogger("bocomadp.tool_access")
router = platform_router(prefix="/api", tags=["platform-tool-access"])


class ToolAccessPayload(BaseModel):
    model_config = {"extra": "forbid"}
    agents: list[str] = Field(default_factory=list)


def _client() -> ManageClient:
    return ManageClient(SdkAdapterSettings.from_env())


def _entry_code(item: Any) -> str:
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        return str(item.get("tool_code") or item.get("toolCode") or "").strip()
    return ""


def _local_tool_view(item: dict[str, Any]) -> dict[str, Any]:
    code = str(item.get("toolCode") or item.get("tool_code") or "").strip()
    display = (
        TOOL_DISPLAY_NAMES.get(code)
        or item.get("displayName")
        or item.get("tool_name")
        or code
    )
    return {
        "tool_code": code,
        "tool_type": "local_func",
        "display_name": str(display),
        "description": str(item.get("description") or ""),
    }


def _mcp_tool_view(item: dict[str, Any]) -> dict[str, Any]:
    code = str(item.get("toolCode") or item.get("tool_code") or "").strip()
    return {
        "tool_code": code,
        "tool_type": str(item.get("toolType") or item.get("tool_type") or "mcp"),
        "display_name": str(item.get("toolName") or item.get("tool_name") or code),
        "description": str(item.get("description") or ""),
    }


async def _catalogs(client: ManageClient) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    local_result = await client.list_local_tools()
    local_items = local_result.get("items", []) if isinstance(local_result, dict) else []
    local: dict[str, dict[str, Any]] = {}
    for item in local_items:
        if isinstance(item, dict):
            view = _local_tool_view(item)
            if view["tool_code"]:
                local[view["tool_code"]] = view
    mcp_result = await client.list_resources("tools", limit=500)
    mcp_items = mcp_result.get("items", []) if isinstance(mcp_result, dict) else []
    mcp: dict[str, dict[str, Any]] = {}
    for item in mcp_items:
        if not isinstance(item, dict):
            continue
        view = _mcp_tool_view(item)
        if view["tool_code"] and not str(view["tool_type"]).startswith("local"):
            mcp[view["tool_code"]] = view
    return local, mcp


async def _agents_with_profiles(
    service: AgentService,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    result = await service.list_agents(limit=1000, offset=0)
    agents = result.get("items", [])

    async def _profile(code: str) -> tuple[str, dict[str, Any]]:
        try:
            return code, await service.get_profile(code) or {}
        except Exception:  # noqa: BLE001 - 单智能体读取失败不影响目录
            logger.warning("tool access: profile failed agent=%s", code, exc_info=True)
            return code, {}

    pairs = await asyncio.gather(
        *(_profile(str(agent.get("agent_code") or "")) for agent in agents),
        return_exceptions=False,
    )
    return agents, dict(pairs)


def _bindings(
    agents: list[dict[str, Any]],
    profiles: dict[str, dict[str, Any]],
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    local_map: dict[str, list[str]] = {}
    mcp_map: dict[str, list[str]] = {}
    for agent in agents:
        code = str(agent.get("agent_code") or "")
        profile = profiles.get(code) or {}
        for name in (profile.get("agent") or {}).get("local_tools") or []:
            key = str(name or "").strip()
            if key and code not in local_map.setdefault(key, []):
                local_map[key].append(code)
        for entry in profile.get("tools") or []:
            key = _entry_code(entry)
            if key and code not in mcp_map.setdefault(key, []):
                mcp_map[key].append(code)
    return local_map, mcp_map


@router.get("/tool-access")
async def list_tool_access(request: Request, keyword: str = "") -> dict[str, Any]:
    """列出本地工具与 MCP 及其可使用的智能体。"""
    current_user(request)
    client = _client()
    service = AgentService(client)
    local, mcp = await _catalogs(client)
    agents, profiles = await _agents_with_profiles(service)
    local_map, mcp_map = _bindings(agents, profiles)
    kw = keyword.strip().lower()
    items: list[dict[str, Any]] = []
    for code, view in {**local, **mcp}.items():
        item = {
            **view,
            "agents": sorted(
                (local_map if view["tool_type"] == "local_func" else mcp_map).get(code, [])
            ),
        }
        if kw and kw not in code.lower() and kw not in str(item.get("display_name", "")).lower():
            continue
        items.append(item)
    items.sort(key=lambda item: (0 if item["tool_type"] == "local_func" else 1, item["tool_code"]))
    return {
        "items": items,
        "total": len(items),
        "agents": [
            {
                "agent_code": str(agent.get("agent_code") or ""),
                "name": str(agent.get("name") or agent.get("agent_code") or ""),
                "owner": str(agent.get("created_by") or ""),
            }
            for agent in agents
        ],
    }


@router.put("/tool-access/{kind}/{tool_code}")
async def set_tool_access(
    kind: str, tool_code: str, payload: ToolAccessPayload, request: Request
) -> dict[str, Any]:
    """设置指定工具/MCP 可使用的智能体列表（全量覆盖）。"""
    actor = current_user(request)
    reviewer = await is_reviewer(actor)
    is_local = kind in ("local", "local_func")
    code = normalize_tool_name(tool_code) if is_local else str(tool_code or "").strip()
    client = _client()
    service = AgentService(client)
    local, mcp = await _catalogs(client)
    if is_local and code not in local:
        raise HTTPException(status_code=404, detail=f"本地工具不存在：{code}")
    if not is_local and code not in mcp:
        raise HTTPException(status_code=404, detail=f"MCP 工具不存在：{code}")

    agents, profiles = await _agents_with_profiles(service)
    agent_codes = {str(agent.get("agent_code") or "") for agent in agents}
    desired: list[str] = []
    for raw in payload.agents:
        target = str(raw or "").strip()
        if target and target not in desired:
            desired.append(target)
    unknown = [target for target in desired if target not in agent_codes]
    if unknown:
        raise HTTPException(
            status_code=404, detail=f"智能体不存在：{', '.join(unknown)}"
        )

    local_map, mcp_map = _bindings(agents, profiles)
    current = local_map.get(code, []) if is_local else mcp_map.get(code, [])
    to_add = [target for target in desired if target not in current]
    to_remove = [target for target in current if target not in desired]
    changed = set(to_add) | set(to_remove)
    if not reviewer:
        for target in changed:
            owner = str((profiles.get(target) or {}).get("created_by") or "")
            agent_owner = next(
                (
                    str(agent.get("created_by") or "")
                    for agent in agents
                    if str(agent.get("agent_code") or "") == target
                ),
                owner,
            )
            if agent_owner != actor:
                raise HTTPException(
                    status_code=403,
                    detail=f"当前用户无权修改智能体 {target} 的工具权限",
                )

    for target in sorted(changed):
        profile = profiles.get(target) or {}
        try:
            if is_local:
                current_local = list(
                    (profile.get("agent") or {}).get("local_tools") or []
                )
                new_local = [
                    item for item in current_local if item != code
                ]
                if target in to_add:
                    new_local.append(code)
                await service.update_agent(target, {"local_tools": new_local})
            else:
                entries = list(profile.get("tools") or [])
                new_entries = [
                    item for item in entries if _entry_code(item) != code
                ]
                if target in to_add:
                    new_entries.append(code)
                await service.update_profile(target, {"tools": new_entries})
            try:
                from ..versions.service import record_agent_version

                await record_agent_version(target)
            except Exception:  # noqa: BLE001 - 版本补记失败不阻断权限变更
                logger.warning("tool access: record version failed agent=%s", target)
        except (ManageClientError, AgentServiceError) as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "tool_code": code,
        "tool_type": "local_func" if is_local else "mcp",
        "agents": sorted(desired),
        "added": sorted(to_add),
        "removed": sorted(to_remove),
    }


__all__ = ["router"]
