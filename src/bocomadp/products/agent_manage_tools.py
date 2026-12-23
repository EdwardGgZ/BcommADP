"""智能体查询与维护的运行期工具。

供 ``_agent-creator`` 在工作台会话中查询、更新智能体及其技能/工具/workspace
配置；所有读写经 ``AgentService`` 走 SDK manage API，平台不保留副本。
"""

from __future__ import annotations

import json
from typing import Any

from ..adapters.bocomagent import get_session_context
from ..config import PlatformSettings, SdkAdapterSettings
from ..ids import normalize_agent_code
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError
from ..services.skill_service import SkillService, SkillServiceError
from .ownership import OwnershipError, require_agent_owner

TOOL_NAMES = (
    "platform_list_agents",
    "platform_get_agent",
    "platform_update_agent",
    "platform_list_tools_for_agent",
    "platform_set_agent_tools",
)

LIST_AGENTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "keyword": {"type": "string", "description": "按名称/描述关键词过滤"},
        "limit": {"type": "integer", "description": "每页数量，默认 50"},
        "offset": {"type": "integer", "description": "偏移量，默认 0"},
    },
}

GET_AGENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "agent_code": {"type": "string", "description": "智能体 agent_code"},
    },
    "required": ["agent_code"],
}

UPDATE_AGENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "agent_code": {"type": "string", "description": "目标智能体 agent_code"},
        "name": {"type": "string", "description": "智能体名称"},
        "description": {"type": "string", "description": "智能体描述"},
        "system_prompt": {"type": "string", "description": "系统提示词"},
        "model_name": {"type": "string", "description": "模型名"},
        "skills": {
            "type": "array",
            "items": {"type": "string"},
            "description": "技能绑定全量列表（skill_code），传入即覆盖",
        },
        "tools": {
            "type": "array",
            "items": {"type": "string"},
            "description": "MCP 工具绑定全量列表（tool_code），传入即覆盖",
        },
        "workspace": {
            "type": "boolean",
            "description": "Workspace 开关，按平台隔离配置写入 config.workspace",
        },
    },
    "required": ["agent_code"],
}

LIST_TOOLS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "agent_code": {"type": "string", "description": "目标智能体 agent_code"},
    },
    "required": ["agent_code"],
}

SET_AGENT_TOOLS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "agent_code": {"type": "string", "description": "目标智能体 agent_code"},
        "tools": {
            "type": "array",
            "description": "MCP 工具绑定全量列表；元素为 tool_code 或 {tool_code, tool_filter}",
            "items": {
                "oneOf": [
                    {"type": "string"},
                    {
                        "type": "object",
                        "properties": {
                            "tool_code": {"type": "string"},
                            "tool_filter": {"type": "object"},
                        },
                        "required": ["tool_code"],
                    },
                ]
            },
        },
        "local_tools": {
            "type": "array",
            "items": {"type": "string"},
            "description": "本地工具名全量列表；传入即覆盖 agent.local_tools",
        },
    },
    "required": ["agent_code"],
}


def _client() -> ManageClient:
    return ManageClient(SdkAdapterSettings.from_env())


def _skill_service(client: ManageClient) -> SkillService:
    return SkillService(client)


def _operator() -> str:
    return get_session_context().user_id()


def _ok(**data: Any) -> str:
    return json.dumps({"success": True, **data}, ensure_ascii=False)


def _err(message: str) -> str:
    return json.dumps({"success": False, "error": message}, ensure_ascii=False)


def _detail(exc: Exception) -> str:
    return str(getattr(exc, "detail", None) or exc)


async def _profile_detail(
    service: AgentService,
    agent_code: str,
    *,
    operator: str = "",
    skill_service: SkillService | None = None,
) -> dict[str, Any]:
    profile = await service.get_profile(agent_code)
    skills = list(profile.get("skills") or [])
    if operator and skill_service is not None:
        private = await skill_service.list_bound_private(operator, agent_code)
        skills.extend(
            {
                "skill_code": item["skill_code"],
                "skill_name": item["skill_name"],
                "description": item["description"],
                "private": True,
            }
            for item in private
        )
    return {
        "agent_code": agent_code,
        "agent": profile.get("agent") or {},
        "config": profile.get("config") or {},
        "skills": skills,
        "tools": profile.get("tools") or [],
    }


async def _require_access(
    service: AgentService, agent_code: str, operator: str
) -> dict[str, Any]:
    return await require_agent_owner(
        service, agent_code, operator, allow_reviewer=True
    )


def _tool_option(service: AgentService, raw: dict[str, Any], *, local: bool) -> dict[str, Any]:
    view = service.to_platform(raw)
    code = str(view.get("tool_code") or "")
    if local:
        return {
            "tool_code": code,
            "display_name": str(view.get("display_name") or code),
            "description": str(view.get("description") or ""),
            "tool_type": str(view.get("tool_type") or "local_func"),
        }
    return {
        "tool_code": code,
        "tool_name": str(view.get("tool_name") or code),
        "description": str(view.get("description") or ""),
        "tool_type": str(view.get("tool_type") or "mcp"),
        "enabled": view.get("status") == 1,
    }


async def list_agents(
    keyword: str = "", limit: int = 50, offset: int = 0
) -> str:
    operator = _operator()
    if not operator:
        return _err("无法识别当前用户身份")
    try:
        result = await AgentService(_client()).list_agents(
            keyword=keyword or None,
            limit=limit,
            offset=offset,
            owner=operator,
        )
    except (ManageClientError, AgentServiceError, ValueError) as exc:
        return _err(_detail(exc))
    return _ok(items=result["items"], total=result["total"])


async def get_agent(agent_code: str) -> str:
    operator = _operator()
    if not operator:
        return _err("无法识别当前用户身份")
    try:
        code = normalize_agent_code(agent_code)
        client = _client()
        service = AgentService(client)
        await _require_access(service, code, operator)
        detail = await _profile_detail(
            service, code, operator=operator, skill_service=_skill_service(client)
        )
    except (ManageClientError, AgentServiceError, OwnershipError, ValueError) as exc:
        return _err(_detail(exc))
    return _ok(**detail)


async def update_agent(
    agent_code: str,
    name: str | None = None,
    description: str | None = None,
    system_prompt: str | None = None,
    model_name: str | None = None,
    skills: list[str] | None = None,
    tools: list[str] | None = None,
    workspace: bool | None = None,
) -> str:
    operator = _operator()
    if not operator:
        return _err("无法识别当前用户身份")
    if skills is not None and not isinstance(skills, list):
        return _err("skills 必须为字符串数组")
    if tools is not None and not isinstance(tools, list):
        return _err("tools 必须为字符串数组")
    if workspace is not None and not isinstance(workspace, bool):
        return _err("workspace 必须为布尔值")
    scalar: dict[str, Any] = {}
    for key, value in (
        ("name", name),
        ("description", description),
        ("system_prompt", system_prompt),
        ("model_name", model_name),
    ):
        if value is not None:
            scalar[key] = value
    profile_payload: dict[str, Any] = {}
    if tools is not None:
        profile_payload["tools"] = tools
    if workspace is not None:
        profile_payload["config"] = {
            "workspace": PlatformSettings.from_env().workspace_config(
                enabled=workspace
            )
        }
    if not scalar and not profile_payload and skills is None:
        return _err("未提供可更新的字段")
    try:
        code = normalize_agent_code(agent_code)
        client = _client()
        service = AgentService(client)
        skill_service = _skill_service(client)
        await _require_access(service, code, operator)
        private_codes: list[str] = []
        if skills is not None:
            public_codes, private_codes = await skill_service.split_skill_codes(
                operator, skills
            )
            profile_payload["skills"] = public_codes
        if scalar:
            await service.update_agent(code, scalar)
        if profile_payload:
            await service.update_profile(code, profile_payload)
        if skills is not None:
            await skill_service.replace_private_bindings(
                operator, code, private_codes
            )
        from ..versions.service import record_agent_version

        try:
            await record_agent_version(code)
        except Exception:  # noqa: BLE001 - 版本补记失败不改变配置结果
            import logging

            logging.getLogger("bocomadp.agent_manage_tools").warning(
                "记录智能体版本失败 agent=%s", code, exc_info=True
            )
        detail = await _profile_detail(
            service, code, operator=operator, skill_service=skill_service
        )
    except (
        ManageClientError,
        AgentServiceError,
        OwnershipError,
        SkillServiceError,
        ValueError,
    ) as exc:
        return _err(_detail(exc))
    return _ok(**detail)


async def list_tools_for_agent(agent_code: str) -> str:
    operator = _operator()
    if not operator:
        return _err("无法识别当前用户身份")
    try:
        code = normalize_agent_code(agent_code)
        client = _client()
        service = AgentService(client)
        await _require_access(service, code, operator)
        profile = await service.get_profile(code)
        agent = profile.get("agent") or {}
        tools_result = await client.list_resources("tools", limit=500)
        raw_tools = (
            tools_result.get("items", [])
            if isinstance(tools_result, dict)
            else []
        )
        local_result = await client.list_local_tools()
        raw_locals = (
            local_result.get("items", [])
            if isinstance(local_result, dict)
            else []
        )
        available_tools = [
            _tool_option(service, item, local=False)
            for item in raw_tools
            if isinstance(item, dict)
        ]
        available_local = [
            _tool_option(service, item, local=True)
            for item in raw_locals
            if isinstance(item, dict)
        ]
    except (ManageClientError, AgentServiceError, OwnershipError, ValueError) as exc:
        return _err(_detail(exc))
    return _ok(
        agent_code=code,
        tools=profile.get("tools") or [],
        local_tools=agent.get("local_tools") or [],
        available_tools=available_tools,
        available_local_tools=available_local,
    )


async def set_agent_tools(
    agent_code: str,
    tools: list[Any] | None = None,
    local_tools: list[str] | None = None,
) -> str:
    operator = _operator()
    if not operator:
        return _err("无法识别当前用户身份")
    if tools is None and local_tools is None:
        return _err("tools 与 local_tools 至少提供一个")
    if tools is not None and not isinstance(tools, list):
        return _err("tools 必须为数组")
    if local_tools is not None:
        if not isinstance(local_tools, list) or not all(
            isinstance(item, str) and item.strip() for item in local_tools
        ):
            return _err("local_tools 必须为非空字符串数组")
        local_tools = [item.strip() for item in local_tools]
    try:
        code = normalize_agent_code(agent_code)
        service = AgentService(_client())
        await _require_access(service, code, operator)
        if tools is not None:
            await service.update_profile(code, {"tools": tools})
        if local_tools is not None:
            await service.update_agent(code, {"local_tools": local_tools})
        from ..versions.service import record_agent_version

        try:
            await record_agent_version(code)
        except Exception:  # noqa: BLE001 - 版本补记失败不改变配置结果
            import logging

            logging.getLogger("bocomadp.agent_manage_tools").warning(
                "记录智能体版本失败 agent=%s", code, exc_info=True
            )
        profile = await service.get_profile(code)
        agent = profile.get("agent") or {}
    except (ManageClientError, AgentServiceError, OwnershipError, ValueError) as exc:
        return _err(_detail(exc))
    return _ok(
        agent_code=code,
        tools=profile.get("tools") or [],
        local_tools=agent.get("local_tools") or [],
    )


TOOL_SPECS: tuple[tuple[str, Any, str, dict[str, Any]], ...] = (
    (
        "platform_list_agents",
        list_agents,
        "列出平台可见智能体（按 agent_code 标识，返回 snake_case 结构）",
        LIST_AGENTS_SCHEMA,
    ),
    (
        "platform_get_agent",
        get_agent,
        "查询单个智能体详情（基础配置、技能、工具与 workspace 等配置块）",
        GET_AGENT_SCHEMA,
    ),
    (
        "platform_update_agent",
        update_agent,
        "更新智能体基础信息和技能/工具绑定/workspace 开关（全量覆盖传入列表）",
        UPDATE_AGENT_SCHEMA,
    ),
    (
        "platform_list_tools_for_agent",
        list_tools_for_agent,
        "查询指定智能体当前绑定的工具与可选工具清单",
        LIST_TOOLS_SCHEMA,
    ),
    (
        "platform_set_agent_tools",
        set_agent_tools,
        "设置指定智能体的 MCP 工具与本地工具绑定列表（全量覆盖）",
        SET_AGENT_TOOLS_SCHEMA,
    ),
)
