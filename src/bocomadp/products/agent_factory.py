"""一句话创建智能体/编排的工厂工具。

由 ``_agent-creator`` 调用：根据用户的一句话需求自动选择单智能体或 SDK
可执行的编排模式，创建成员智能体并写入 SDK 意图与映射。``SUPERVISOR`` /
``GRAPH`` 依赖启动期预装配实例，不纳入配置化创建。
"""

from __future__ import annotations

import json
import secrets
from typing import Any

from ..adapters.bocomagent import get_session_context
from ..config import PlatformSettings, SdkAdapterSettings
from ..scenarios import UNSCOPED_SCENE, generated_agent_code
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError
from ..services.skill_service import SkillService, SkillServiceError
from .prompt_templates import (
    DEFAULT_TEMPLATE_ID,
    default_member_prompt,
)
from .store import get_product_repository
from .orchestration import (
    EXECUTABLE_PATTERNS,
    MAX_ROUNDS_PATTERNS,
    MIN_SUB_AGENTS,
    SINGLE_AGENT,
    OrchestrationError,
    OrchestrationService,
)

TOOL_NAME = "create_agent_app"

CREATE_AGENT_APP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "requirement": {
            "type": "string",
            "description": "用户的一句话创建需求原文，用于在 pattern_type=AUTO 时判断编排模式",
        },
        "name": {
            "type": "string",
            "description": "应用或编排名称",
        },
        "description": {
            "type": "string",
            "description": "应用或编排的用途说明",
        },
        "pattern_type": {
            "type": "string",
            "enum": [
                "AUTO",
                "SINGLE_AGENT",
                "ROUTING",
                "PIPELINE_SEQUENTIAL",
                "PIPELINE_PARALLEL",
                "PIPELINE_LOOP",
                "MSGHUB",
                "DEBATE",
                "TODO_LIST",
            ],
            "description": (
                "编排模式。请优先根据需求显式选择；无法判断时填 AUTO，"
                "由平台在单智能体与可执行编排模式间自动选择"
            ),
        },
        "members": {
            "type": "array",
            "description": "参与智能体列表；单智能体模式只提供一个成员",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "成员智能体名称"},
                    "description": {"type": "string", "description": "成员职责说明"},
                    "system_prompt": {
                        "type": "string",
                        "description": (
                            "成员系统提示词，必须按模板分块书写：必填 Markdown 二级标题"
                            "## 角色定位、## 业务范围与边界，"
                            "可选 ## 输出规范、## 工具与知识使用、## 示例；每个板块需填写具体内容。"
                        ),
                    },
                    "model_name": {"type": "string", "description": "可选模型名"},
                    "skills": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "成员技能编码白名单（skill_code 列表）",
                    },
                    "tools": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "成员工具编码白名单（tool_code 列表）",
                    },
                    "workspace": {
                        "type": "boolean",
                        "description": "是否启用会话 Workspace；未声明时使用平台默认配置",
                    },
                },
                "required": ["name", "system_prompt"],
            },
        },
        "main_agent_index": {
            "type": "integer",
            "description": "主控/规划智能体在 members 中的下标，默认 0",
        },
        "typical_questions": {
            "type": "array",
            "items": {"type": "string"},
            "description": "触发该编排的典型用户问法",
        },
        "max_rounds": {
            "type": "integer",
            "description": "仅 MSGHUB / DEBATE 生效的最大轮次",
        },
    },
    "required": ["requirement", "name", "description", "members"],
}

_PATTERN_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("DEBATE", ("辩论", "正反方", "裁判", "反驳", "debate")),
    ("MSGHUB", ("群聊", "圆桌", "头脑风暴", "讨论", "轮流发言", "brainstorm")),
    (
        "TODO_LIST",
        ("拆解", "分解", "子任务", "多步骤", "分步骤", "计划", "规划", "依赖", "todo", "decompose", "plan"),
    ),
    ("PIPELINE_LOOP", ("循环", "迭代", "反复", "多轮优化", "loop", "iterate", "refine")),
    ("ROUTING", ("路由", "分派", "派给", "最合适", "选择合适", "route", "dispatch")),
    (
        "PIPELINE_SEQUENTIAL",
        ("顺序", "依次", "串行", "前后衔接", "流水线", "阶段", "sequential", "chain"),
    ),
)


def auto_select_pattern(requirement: str, member_count: int) -> str:
    """无显式模式时的确定性选择规则；默认并行分析，单成员回落单智能体。"""
    if member_count <= 1:
        return SINGLE_AGENT
    text = str(requirement or "").lower()
    for pattern, keywords in _PATTERN_KEYWORDS:
        if any(keyword in text for keyword in keywords):
            if member_count < MIN_SUB_AGENTS.get(pattern, 1):
                continue
            return pattern
    return "PIPELINE_PARALLEL"


def _service() -> AgentService:
    return AgentService(
        ManageClient(SdkAdapterSettings.from_env()),
        get_product_repository(),
    )


def _orchestration_service() -> OrchestrationService:
    client = ManageClient(SdkAdapterSettings.from_env())
    return OrchestrationService(client, AgentService(client))


def _skill_service(client: ManageClient) -> SkillService:
    return SkillService(client)


def _operator() -> str:
    return get_session_context().user_id()


def _member_profile(
    member: dict[str, Any], *, public_skills: list[str] | None = None
) -> dict[str, Any]:
    """构造成员 profile 写入载荷：技能/工具白名单与 workspace 开关。"""
    workspace = member.get("workspace", True)
    if not isinstance(workspace, bool):
        raise ValueError("成员 workspace 必须为布尔值")
    profile: dict[str, Any] = {
        "config": {
            "workspace": PlatformSettings.from_env().workspace_config(
                enabled=workspace
            )
        }
    }
    if "skills" in member:
        profile["skills"] = list(public_skills or [])
    if "tools" in member:
        tools = member.get("tools")
        if tools is None:
            tools = []
        if not isinstance(tools, list):
            raise ValueError("成员 tools 必须为字符串数组")
        profile["tools"] = tools
    return profile


async def _create_member(
    service: AgentService,
    skill_service: SkillService,
    member: dict[str, Any],
    *,
    operator: str | None = None,
) -> tuple[str, dict[str, Any]]:
    name = str(member.get("name") or "").strip()
    if not name:
        raise ValueError("成员名称不能为空")
    description = str(member.get("description") or "").strip()
    system_prompt = str(member.get("system_prompt") or "").strip()
    if not system_prompt:
        system_prompt = default_member_prompt(name, description)
    payload: dict[str, Any] = {
        "name": name,
        "description": description,
        "system_prompt": system_prompt,
        "prompt_template_id": DEFAULT_TEMPLATE_ID,
        "agent_type": "NORMAL",
        "status": 1,
        "scene_code": "",
    }
    model_name = str(member.get("model_name") or "").strip()
    if model_name:
        payload["model_name"] = model_name
    private_skills: list[str] = []
    public_skills: list[str] | None = None
    if "skills" in member:
        raw_skills = member.get("skills")
        if raw_skills is None:
            raw_skills = []
        if not isinstance(raw_skills, list):
            raise ValueError("成员 skills 必须为字符串数组")
        if operator:
            public_skills, private_skills = await skill_service.split_skill_codes(
                operator, raw_skills
            )
        else:
            public_skills = [str(code) for code in raw_skills if str(code).strip()]
    profile = _member_profile(member, public_skills=public_skills)
    initial = generated_agent_code(name, UNSCOPED_SCENE)
    candidate = initial
    for attempt in range(4):
        if attempt > 0:
            candidate = f"{UNSCOPED_SCENE}_{secrets.token_hex(4)}"
        try:
            result = await service.create_agent(
                candidate, payload, operator=operator
            )
        except ManageClientError as exc:
            if exc.status_code == 409 and attempt < 3:
                continue
            raise
        try:
            await service.update_profile(candidate, profile)
            if private_skills and operator:
                await skill_service.replace_private_bindings(
                    operator, candidate, private_skills
                )
        except Exception:
            try:
                await skill_service.purge_agent_bindings(candidate)
            except Exception:  # noqa: BLE001 - 回滚尽力而为
                pass
            try:
                await service.delete_agent(candidate)
            except Exception:  # noqa: BLE001 - 回滚尽力而为
                pass
            raise
        return candidate, result
    raise ManageClientError(409, f"agent_code 生成冲突：{initial}")


def _error(message: str, **extra: Any) -> str:
    return json.dumps(
        {"success": False, "error": message, **extra}, ensure_ascii=False
    )


def _resolve_pattern(
    raw_pattern: Any, requirement: str, member_count: int
) -> tuple[str | None, str | None]:
    requested = str(raw_pattern or "AUTO").strip().upper()
    if not requested or requested == "AUTO":
        return auto_select_pattern(requirement, member_count), None
    if requested == SINGLE_AGENT:
        return SINGLE_AGENT, None
    if requested in ("SUPERVISOR", "GRAPH"):
        return None, (
            f"{requested} 依赖启动期预装配实例，不能通过一句话创建；"
            "请改用其他可执行编排模式或单智能体"
        )
    if requested not in EXECUTABLE_PATTERNS:
        available = " / ".join(["AUTO", SINGLE_AGENT, *sorted(EXECUTABLE_PATTERNS)])
        return None, f"未知编排模式：{requested}（可选：{available}）"
    return requested, None


async def create_agent_app(
    requirement: str = "",
    name: str = "",
    description: str = "",
    pattern_type: str = "AUTO",
    members: list[dict[str, Any]] | None = None,
    main_agent_index: int = 0,
    typical_questions: list[str] | None = None,
    max_rounds: int | None = None,
) -> str:
    """按一句话需求创建单智能体或编排集合，并自动/显式选择 SDK 编排模式。"""
    app_name = str(name or "").strip()
    if not app_name:
        return _error("name 不能为空")
    member_list = list(members or [])
    if not member_list:
        return _error("members 至少需要一个成员智能体")
    pattern, error = _resolve_pattern(pattern_type, requirement, len(member_list))
    if error:
        return _error(error)
    assert pattern is not None
    if pattern == SINGLE_AGENT and len(member_list) != 1:
        return _error("SINGLE_AGENT 只能创建一个成员；多智能体请选择编排模式")
    if pattern != SINGLE_AGENT:
        if max_rounds is not None and pattern not in MAX_ROUNDS_PATTERNS:
            return _error("max_rounds 仅适用于 MSGHUB / DEBATE")
        try:
            main_index = int(main_agent_index or 0)
        except (TypeError, ValueError):
            return _error("main_agent_index 必须为整数")
        if main_index < 0 or main_index >= len(member_list):
            return _error("main_agent_index 超出 members 范围")

    operator = _operator()
    if not operator:
        return _error("无法识别当前用户身份")
    service = _service()
    orch_service = _orchestration_service()
    client = getattr(service, "client", None) or ManageClient(
        SdkAdapterSettings.from_env()
    )
    skill_service = _skill_service(client)
    created_codes: list[str] = []
    created_views: list[dict[str, Any]] = []
    try:
        for member in member_list:
            code, view = await _create_member(
                service, skill_service, member, operator=operator
            )
            created_codes.append(code)
            created_views.append(view)
        if pattern == SINGLE_AGENT:
            return json.dumps(
                {
                    "success": True,
                    "pattern_type": SINGLE_AGENT,
                    "agent_code": created_codes[0],
                    "agent": created_views[0],
                },
                ensure_ascii=False,
            )
        main_code = created_codes[int(main_agent_index or 0)]
        orchestration = await orch_service.create_orchestration(
            {
                "name": app_name,
                "description": str(description or "").strip(),
                "category": "",
                "typical_questions": list(typical_questions or []),
                "pattern_type": pattern,
                "sub_agent_names": created_codes,
                "agent": main_code,
                "max_rounds": max_rounds,
                "status": 1,
            },
            operator=operator,
        )
        return json.dumps(
            {
                "success": True,
                "pattern_type": orchestration["pattern_type"],
                "intent_type": orchestration["intent_type"],
                "orchestration": orchestration,
                "agent_codes": created_codes,
                "agents": created_views,
            },
            ensure_ascii=False,
        )
    except (
        ManageClientError,
        AgentServiceError,
        OrchestrationError,
        SkillServiceError,
        ValueError,
    ) as exc:
        for code in reversed(created_codes):
            try:
                await skill_service.purge_agent_bindings(code)
            except Exception:  # noqa: BLE001
                pass
            try:
                await service.delete_agent(code)
            except Exception:  # noqa: BLE001 - 回滚尽力而为
                pass
        detail = getattr(exc, "detail", None) or str(exc)
        return _error(str(detail))
    except Exception as exc:  # noqa: BLE001 - 工具层返回可读错误给模型
        for code in reversed(created_codes):
            try:
                await skill_service.purge_agent_bindings(code)
            except Exception:  # noqa: BLE001
                pass
            try:
                await service.delete_agent(code)
            except Exception:  # noqa: BLE001
                pass
        return _error(str(exc))
