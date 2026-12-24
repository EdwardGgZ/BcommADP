"""平台技能能力的运行期工具。

供 ``_agent-creator`` 在工作台会话中直接调用：技能市场搜索/读取/安装、
个人技能创建/查询、技能绑定/解绑与发布，全部转交 ``SkillService``。
上传、创建与 SkillHub 安装对当前用户私有；只有发布才进入公共技能库。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from ..adapters.bocomagent import get_session_context
from ..config import SdkAdapterSettings
from ..ids import normalize_agent_code
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.skill_service import (
    SkillNotFoundError,
    SkillService,
    SkillServiceError,
)

logger = logging.getLogger("bocomadp.skill_tools")

TOOL_NAMES = (
    "platform_list_skill_hub",
    "platform_get_skill_hub",
    "platform_install_skill",
    "platform_create_skill",
    "platform_list_skills",
    "platform_get_skill",
    "platform_bind_skill",
)

LIST_SKILL_HUB_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "keyword": {"type": "string", "description": "技能名称或关键词"},
        "page": {"type": "integer", "description": "页码，从 1 开始"},
        "size": {"type": "integer", "description": "每页数量"},
        "label": {"type": "string", "description": "标签过滤，逗号分隔"},
        "sort": {"type": "string", "description": "排序方式"},
    },
}

GET_SKILL_HUB_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "skill_code": {"type": "string", "description": "技能市场中的技能名"},
    },
    "required": ["skill_code"],
}

INSTALL_SKILL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "skill_code": {"type": "string", "description": "技能市场中的技能名"},
        "name": {"type": "string", "description": "安装后的技能显示名，默认同技能名"},
        "description": {"type": "string", "description": "技能说明"},
    },
    "required": ["skill_code"],
}

CREATE_SKILL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "skill_code": {"type": "string", "description": "技能编码（字母数字下划线短横线）"},
        "skill_name": {"type": "string", "description": "技能显示名"},
        "description": {"type": "string", "description": "技能说明"},
        "content": {"type": "string", "description": "SKILL.md 正文"},
        "files": {
            "type": "array",
            "description": "技能包附加文件（脚本、参考资料等文本文件）",
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    "required": ["skill_code", "content"],
}

LIST_SKILLS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "keyword": {"type": "string", "description": "按技能编码/名称/说明过滤"},
    },
}

GET_SKILL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "skill_code": {"type": "string", "description": "技能编码"},
    },
    "required": ["skill_code"],
}

BIND_SKILL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "agent_code": {"type": "string", "description": "目标智能体 agent_code"},
        "skill_code": {"type": "string", "description": "技能编码"},
        "action": {
            "type": "string",
            "enum": ["bind", "unbind"],
            "description": "绑定或解绑，默认 bind",
        },
    },
    "required": ["agent_code", "skill_code"],
}


def _service() -> SkillService:
    return SkillService(ManageClient(SdkAdapterSettings.from_env()))


def _operator() -> str:
    return get_session_context().user_id()


async def _login_name() -> str:
    """当前会话用户的 OA 登录名；优先可信主体透传，缺失时查平台用户档案。"""
    context = get_session_context()
    name = str(context.login_name() or "").strip()
    if name:
        return name
    operator = context.user_id()
    if not operator:
        return ""
    from .identity import resolve_login_name

    try:
        return await resolve_login_name(operator)
    except Exception:  # noqa: BLE001 - 档案不可用时至少保留 per-user 身份
        logger.warning("解析用户 OA 登录名失败 user=%s", operator, exc_info=True)
        return operator


def _ok(**data: Any) -> str:
    return json.dumps({"success": True, **data}, ensure_ascii=False)


def _err(message: str) -> str:
    return json.dumps({"success": False, "error": message}, ensure_ascii=False)


def _error_detail(exc: Exception) -> str:
    return str(getattr(exc, "detail", None) or exc)


async def list_skill_hub(
    keyword: str = "",
    page: int = 1,
    size: int = 10,
    label: str = "",
    sort: str = "",
) -> str:
    try:
        result = await _service().list_hub_cards(
            keyword=keyword,
            page=page,
            size=size,
            label=label,
            sort=sort,
            login_name=await _login_name(),
        )
    except (ManageClientError, SkillServiceError) as exc:
        return _err(_error_detail(exc))
    if result["degraded"]:
        return _err(result.get("detail") or "技能市场暂不可用")
    items = [
        {
            "skill_code": card["skill_code"],
            "name": card["name"],
            "display_name": card["display_name"],
            "summary": card["summary"],
            "version": card["version"],
            "publisher_name": card["publisher_name"],
            "labels": card["labels"],
        }
        for card in result["items"]
    ]
    return _ok(items=items, total=result["total"])


async def get_skill_hub(skill_code: str) -> str:
    try:
        markdown = await _service().get_hub_content(
            skill_code, login_name=await _login_name()
        )
    except (ManageClientError, SkillServiceError) as exc:
        return _err(_error_detail(exc))
    return _ok(skill_code=skill_code, markdown=markdown)


async def install_skill(skill_code: str, name: str = "", description: str = "") -> str:
    try:
        skill = await _service().install_from_hub(
            _operator(),
            skill_code,
            name=name,
            description=description,
            login_name=await _login_name(),
        )
    except (ManageClientError, SkillServiceError) as exc:
        return _err(_error_detail(exc))
    return _ok(skill=skill)


async def create_skill(
    skill_code: str,
    content: str = "",
    skill_name: str = "",
    description: str = "",
    files: list[dict[str, str]] | None = None,
) -> str:
    package: dict[str, bytes] = {}
    for item in files or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        text = item.get("content")
        if path and isinstance(text, str):
            package[path] = text.encode("utf-8")
    if not content and "SKILL.md" not in package:
        return _err("content 不能为空")
    try:
        skill = await _service().create_private_skill(
            _operator(),
            skill_code,
            skill_name=skill_name,
            description=description,
            markdown=content,
            files=package or None,
            source="workbench",
        )
    except (ManageClientError, SkillServiceError) as exc:
        return _err(_error_detail(exc))
    return _ok(skill=skill)


async def list_skills(keyword: str = "") -> str:
    try:
        result = await _service().list_available_skills(_operator(), keyword)
    except (ManageClientError, SkillServiceError) as exc:
        return _err(_error_detail(exc))
    return _ok(items=result["items"], total=result["total"])


async def get_skill(skill_code: str) -> str:
    service = _service()
    operator = _operator()
    try:
        skill = await service.get_my_skill(operator, skill_code, detail=True)
    except SkillNotFoundError:
        try:
            skill = await service.get_skill(skill_code)
        except (ManageClientError, SkillServiceError) as exc:
            return _err(_error_detail(exc))
    except (ManageClientError, SkillServiceError) as exc:
        return _err(_error_detail(exc))
    return _ok(skill=skill)


async def bind_skill(
    agent_code: str, skill_code: str, action: str = "bind"
) -> str:
    try:
        code = normalize_agent_code(agent_code)
    except Exception as exc:  # noqa: BLE001 - 参数错误返回可读信息
        return _err(str(exc))
    if action not in ("bind", "unbind"):
        return _err("action 仅支持 bind 或 unbind")
    service = _service()
    operator = _operator()
    try:
        if action == "unbind":
            await service.unbind_for_user(code, skill_code, user_id=operator)
        else:
            await service.bind_for_user(code, skill_code, user_id=operator)
    except (ManageClientError, SkillServiceError) as exc:
        return _err(_error_detail(exc))
    try:
        from ..versions.service import record_agent_version

        await record_agent_version(code)
    except Exception:  # noqa: BLE001 - 版本补记失败不改变绑定结果，日志留痕
        logger.warning("记录智能体版本失败 agent=%s", code, exc_info=True)
    return _ok(agent_code=code, skill_code=skill_code, action=action)


TOOL_SPECS: tuple[tuple[str, Any, str, dict[str, Any]], ...] = (
    (
        "platform_list_skill_hub",
        list_skill_hub,
        "搜索技能市场中的技能卡片，返回技能名、简介与版本",
        LIST_SKILL_HUB_SCHEMA,
    ),
    (
        "platform_get_skill_hub",
        get_skill_hub,
        "读取技能市场中指定技能的 SKILL.md 正文",
        GET_SKILL_HUB_SCHEMA,
    ),
    (
        "platform_install_skill",
        install_skill,
        "把技能市场中的技能下载安装到当前用户的私有技能空间",
        INSTALL_SKILL_SCHEMA,
    ),
    (
        "platform_create_skill",
        create_skill,
        "创建当前用户的私有技能（保存 SKILL.md 与配套文件，不改公共技能库）",
        CREATE_SKILL_SCHEMA,
    ),
    (
        "platform_list_skills",
        list_skills,
        "列出当前用户可用的技能（私有技能与公共技能）",
        LIST_SKILLS_SCHEMA,
    ),
    (
        "platform_get_skill",
        get_skill,
        "读取指定技能详情；私有技能返回 SKILL.md 正文与配套文件",
        GET_SKILL_SCHEMA,
    ),
    (
        "platform_bind_skill",
        bind_skill,
        "为当前用户的智能体绑定或解绑技能（支持私有技能与公共技能）",
        BIND_SKILL_SCHEMA,
    ),
)
