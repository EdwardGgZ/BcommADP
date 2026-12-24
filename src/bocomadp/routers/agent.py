"""平台管理端 Agent 路由。"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException, Request

from ..config import PlatformSettings, SdkAdapterSettings
from ..identity import InvalidAgentCodeError
from ..ids import normalize_agent_code
from ..products.credentials import (
    bind_scene,
    resolve_agent_scene_code,
    unbind_scene,
)
from ..products.identity import (
    current_user,
    is_reviewer,
    platform_router,
)
from ..products.market import attach_publish_state, delete_agent_with_review
from ..products.orchestration import OrchestrationError, OrchestrationService
from ..products.ownership import OwnershipError, require_agent_owner
from ..scenarios import (
    NamingError,
    UNSCOPED_SCENE,
    generated_agent_code,
    normalize_scene_code,
)
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError
from ..services.skill_service import (
    SkillConflictError,
    SkillForbiddenError,
    SkillNotFoundError,
    SkillService,
    SkillServiceError,
)
from ..services.tool_service import ToolService
from ..storage import new_repository
from ..versions import AgentVersionService, AgentVersionServiceError

router = platform_router(prefix="/platform/agents", tags=["platform-agents"])

logger = logging.getLogger("bocomadp.agent_routes")


def _service() -> AgentService:
    return AgentService(ManageClient(SdkAdapterSettings.from_env()))


def _orchestration_service() -> OrchestrationService:
    return OrchestrationService(ManageClient(SdkAdapterSettings.from_env()))


def _skill_service() -> SkillService:
    return SkillService(ManageClient(SdkAdapterSettings.from_env()))


def _tool_service() -> ToolService:
    return ToolService(ManageClient(SdkAdapterSettings.from_env()))


def _version_service() -> AgentVersionService:
    settings = PlatformSettings.from_env()
    return AgentVersionService(
        ManageClient(SdkAdapterSettings.from_env()),
        new_repository(settings.storage_backend),
    )


def _as_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ManageClientError):
        return HTTPException(status_code=502, detail=exc.detail)
    if isinstance(exc, AgentServiceError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, AgentVersionServiceError):
        return HTTPException(status_code=502, detail=str(exc))
    raise exc


def _with_skill_display_names(profile: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(profile, dict):
        return profile
    from ..products.tool_names import skill_display_name

    skills = []
    for item in profile.get("skills") or []:
        if isinstance(item, dict):
            code = str(item.get("skill_code") or item.get("skillCode") or "")
            skills.append({**item, "display_name": skill_display_name(code)})
        else:
            skills.append(item)
    return {**profile, "skills": skills}


def _scene_code(payload: dict[str, Any]) -> str:
    try:
        return normalize_scene_code(payload.get("scene_code"))
    except NamingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _agent_code(value: object) -> str:
    try:
        return normalize_agent_code(value)
    except InvalidAgentCodeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _operator(request: Request) -> str:
    """当前操作人：取 SDK 认证后的可信身份，透传给 SDK 作为 created_by。"""
    return current_user(request)


async def _require_owner(
    agent_code: str, request: Request, *, allow_reviewer: bool = True
) -> tuple[str, dict[str, Any]]:
    """校验当前用户对智能体的 owner 权限，返回 ``(operator, agent)``。"""
    code = _agent_code(agent_code)
    operator = current_user(request)
    try:
        agent = await require_agent_owner(
            _service(), code, operator, allow_reviewer=allow_reviewer
        )
    except OwnershipError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc
    return operator, agent


def _skill_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, SkillNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, SkillConflictError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, SkillForbiddenError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, SkillServiceError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, ManageClientError):
        return _as_http_error(exc)
    raise exc


def _sdk_payload(payload: dict[str, Any], scene_code: str) -> dict[str, Any]:
    """把场景码与运行态写入 SDK 载荷。

    SDK 的 ``agent_config.status`` 默认为 0，运行注册表只装载 1；平台没有
    “停用一个智能体”的产品状态，因此创建/复制都按可运行状态写入。
    """
    body = dict(payload)
    body["scene_code"] = "" if scene_code == UNSCOPED_SCENE else scene_code
    body["status"] = 1
    return body


async def _copy_scene_code(body: dict[str, Any], source_code: str) -> str:
    """复制默认继承来源场景；显式 scene_code 优先。"""
    if "scene_code" in body:
        return _scene_code(body)
    source = await _service().get_agent(source_code)
    return _scene_code({"scene_code": source.get("scene_code")})


@router.get("")
async def list_agents(
    request: Request,
    limit: int = 100,
    offset: int = 0,
    keyword: str | None = None,
) -> dict[str, Any]:
    operator = current_user(request)
    owner = None if await is_reviewer(operator) else operator
    try:
        result = await _service().list_agents(
            limit=limit,
            offset=offset,
            keyword=keyword,
            owner=owner,
        )
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc
    items = result.get("items", [])
    try:
        member_index = await _orchestration_service().member_index()
    except (ManageClientError, OrchestrationError) as exc:
        logger.warning("读取编排引用失败，跳过成员标记: %s", exc)
        member_index = {}
    for item in items:
        refs = member_index.get(str(item.get("agent_code") or ""), [])
        item["is_orchestration_member"] = bool(refs)
        item["orchestration_intents"] = refs
    await attach_publish_state(items)
    return result


@router.get("/availability")
async def check_agent_code(agent_code: str) -> dict[str, Any]:
    """校验 agent_code 是否可用：格式合法且 SDK 内不存在同名智能体。"""
    code = _agent_code(agent_code)
    try:
        await _service().get_agent(code)
    except ManageClientError as exc:
        if exc.status_code == 404:
            return {"agent_code": code, "available": True}
        raise _as_http_error(exc) from exc
    except AgentServiceError as exc:
        raise _as_http_error(exc) from exc
    return {"agent_code": code, "available": False}


@router.get("/{agent_code}")
async def get_agent(agent_code: str, request: Request) -> dict[str, Any]:
    _, result = await _require_owner(agent_code, request)
    await attach_publish_state([result])
    return result


@router.get("/{agent_code}/profile")
async def get_agent_profile(agent_code: str, request: Request) -> dict[str, Any]:
    """读取 SDK profile：基础配置 + 四块配置 + 技能/工具绑定。"""
    await _require_owner(agent_code, request)
    try:
        profile = await _service().get_profile(agent_code)
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc
    return _with_skill_display_names(profile)


@router.put("/{agent_code}/profile")
async def update_agent_profile(
    agent_code: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    """按 SDK profile 语义写配置块、技能或工具绑定。"""
    operator, _ = await _require_owner(agent_code, request)
    try:
        result = await _service().update_profile(agent_code, payload)
    except (ManageClientError, AgentServiceError) as exc:
        raise _as_http_error(exc) from exc
    await _record_after_change(_agent_code(agent_code))
    return result


@router.get("/{agent_code}/skills")
async def list_agent_skills(agent_code: str, request: Request) -> dict[str, Any]:
    operator, _ = await _require_owner(agent_code, request)
    profile = _with_skill_display_names(
        await _service().get_profile(agent_code)
    )
    private_items = await _skill_service().list_bound_private(
        operator, agent_code
    )
    items = [*profile["skills"], *private_items]
    return {"items": items, "total": len(items)}


@router.post("/{agent_code}/skills", status_code=201)
async def bind_agent_skill(
    agent_code: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    skill_code = str(payload.get("skill_code") or "").strip()
    if not skill_code:
        raise HTTPException(status_code=400, detail="skill_code is required")
    await _require_owner(agent_code, request, allow_reviewer=False)
    try:
        await _skill_service().bind_for_user(
            agent_code,
            skill_code,
            user_id=current_user(request),
            skill_name=payload.get("skill_name"),
        )
    except (ManageClientError, SkillServiceError) as exc:
        raise _skill_http_error(exc) from exc
    await _record_after_change(_agent_code(agent_code))
    return {"agent_code": _agent_code(agent_code), "skill_code": skill_code}


@router.delete("/{agent_code}/skills/{skill_code}", status_code=204)
async def unbind_agent_skill(
    agent_code: str, skill_code: str, request: Request
) -> None:
    await _require_owner(agent_code, request, allow_reviewer=False)
    try:
        await _skill_service().unbind_for_user(
            agent_code, skill_code, user_id=current_user(request)
        )
    except (ManageClientError, SkillServiceError) as exc:
        raise _skill_http_error(exc) from exc
    await _record_after_change(_agent_code(agent_code))


@router.get("/{agent_code}/tools")
async def list_agent_tools(agent_code: str, request: Request) -> dict[str, Any]:
    await _require_owner(agent_code, request)
    profile = await _service().get_profile(agent_code)
    items = profile["tools"]
    return {"items": items, "total": len(items)}


@router.post("/{agent_code}/tools", status_code=201)
async def bind_agent_tool(
    agent_code: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    tool_code = str(payload.get("tool_code") or "").strip()
    if not tool_code:
        raise HTTPException(status_code=400, detail="tool_code is required")
    await _require_owner(agent_code, request)
    from ..products.tool_names import normalize_tool_name

    tool_code = normalize_tool_name(tool_code)
    try:
        await _tool_service().bind(agent_code, tool_code, tool_filter=payload.get("tool_filter"))
    except ManageClientError as exc:
        raise _as_http_error(exc) from exc
    await _record_after_change(_agent_code(agent_code))
    return {"agent_code": _agent_code(agent_code), "tool_code": tool_code}


@router.delete("/{agent_code}/tools/{tool_code}", status_code=204)
async def unbind_agent_tool(
    agent_code: str, tool_code: str, request: Request
) -> None:
    await _require_owner(agent_code, request)
    from ..products.tool_names import normalize_tool_name

    try:
        await _tool_service().unbind(agent_code, normalize_tool_name(tool_code))
    except ManageClientError as exc:
        raise _as_http_error(exc) from exc
    await _record_after_change(_agent_code(agent_code))


@router.get("/{agent_code}/scene")
async def get_agent_scene(agent_code: str, request: Request) -> dict[str, str]:
    """返回智能体归属场景码；未绑定 ELLM 凭证时归公开作用域。"""
    code = _agent_code(agent_code)
    await _require_owner(code, request)
    return {
        "agent_code": code,
        "scene_code": await resolve_agent_scene_code(code),
    }


async def _record_after_change(
    agent_code: str, scene_code: str | None = None
) -> None:
    """配置变更（字段/技能/工具/profile）后统一补记一个版本快照。"""
    scene = scene_code or await resolve_agent_scene_code(agent_code)
    try:
        await _version_service().record_sdk_state(
            agent_code, scene_code=scene
        )
    except AgentVersionServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


async def _after_create(
    agent_code: str, scene_code: str, operator: str
) -> None:
    """创建/复制成功后的平台侧收尾：场景凭证绑定与首版本记录。"""
    if scene_code != UNSCOPED_SCENE:
        await bind_scene(agent_code, scene_code, user_id=operator)
    try:
        await _version_service().record_sdk_state(
            agent_code, scene_code=scene_code
        )
    except AgentVersionServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("")
async def create_agent_with_generated_code(
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    """创建智能体；未指定 agent_code 时由平台统一生成。

    生成规则见 ``scenarios.naming.generated_agent_code``；显式传入的
    ``agent_code`` 原样使用，供需要固定身份的调用方复用。
    """
    operator = _operator(request)
    scene_code = _scene_code(payload)
    explicit = str(payload.get("agent_code") or "").strip()
    if explicit:
        agent_code = _agent_code(explicit)
        return await _create_agent(agent_code, payload, scene_code, operator=operator)

    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")

    body = _sdk_payload(payload, scene_code)
    body.pop("agent_code", None)
    for attempt in range(3):
        agent_code = generated_agent_code(name, scene_code)
        try:
            result = await _service().create_agent(agent_code, body, operator=operator)
        except ManageClientError as exc:
            if exc.status_code == 409:
                continue
            raise _as_http_error(exc) from exc
        except AgentServiceError as exc:
            raise _as_http_error(exc) from exc
        await _after_create(agent_code, scene_code, operator)
        return result
    raise HTTPException(status_code=409, detail="agent_code 生成冲突，请重试")


@router.post("/{agent_code}")
async def create_agent(
    agent_code: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    agent_code = _agent_code(agent_code)
    return await _create_agent(
        agent_code, payload, _scene_code(payload), operator=_operator(request)
    )


async def _create_agent(
    agent_code: str,
    payload: dict[str, Any],
    scene_code: str,
    *,
    operator: str | None = None,
) -> dict[str, Any]:
    body = _sdk_payload(payload, scene_code)
    body.pop("agent_code", None)
    try:
        result = await _service().create_agent(agent_code, body, operator=operator)
    except ManageClientError as exc:
        if exc.status_code == 409:
            raise HTTPException(
                status_code=409, detail=f"agent_code 已存在：{agent_code}"
            ) from exc
        raise _as_http_error(exc) from exc
    except AgentServiceError as exc:
        raise _as_http_error(exc) from exc
    await _after_create(agent_code, scene_code, operator)
    return result


@router.put("/{agent_code}")
async def update_agent(
    agent_code: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    agent_code = _agent_code(agent_code)
    operator, _ = await _require_owner(agent_code, request)
    body = dict(payload)
    scene_code = _scene_code(body) if "scene_code" in body else None
    if scene_code is not None:
        body = _sdk_payload(body, scene_code)
    try:
        result = await _service().update_agent(agent_code, body)
        if scene_code is not None:
            if scene_code == UNSCOPED_SCENE:
                await unbind_scene(agent_code)
            else:
                await bind_scene(agent_code, scene_code, user_id=operator)
        await _record_after_change(agent_code, scene_code=scene_code)
        return result
    except (ManageClientError, AgentServiceError, AgentVersionServiceError) as exc:
        raise _as_http_error(exc) from exc


@router.get("/{agent_code}/versions")
async def list_agent_versions(agent_code: str, request: Request) -> dict[str, Any]:
    """单智能体的版本列表与开发态/正式态指针，供智能体开发列表使用。"""
    code = _agent_code(agent_code)
    await _require_owner(code, request)
    service = _version_service()
    scene_code = await resolve_agent_scene_code(code)
    published_no = await service.published_version_no(code)
    active_no = await service.active_version_no(code, scene_code=scene_code)
    return {
        "agent_code": code,
        "scene_code": scene_code,
        "active_version_no": active_no,
        "published_version_no": published_no,
        "items": await service.list_versions(code),
    }


@router.post("/{agent_code}/version/record")
async def record_agent_version(agent_code: str, request: Request) -> dict[str, Any]:
    """配置更新后按归属场景码记录版本；未绑定 ELLM 凭证则归公开作用域。"""
    code = _agent_code(agent_code)
    await _require_owner(code, request)
    agent_code = code
    scene_code = await resolve_agent_scene_code(agent_code)
    try:
        version = await _version_service().record_sdk_state(
            agent_code, scene_code=scene_code
        )
    except AgentVersionServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "recorded": True,
        "version_no": version["version_no"] if version else None,
    }


@router.delete("/{agent_code}", status_code=204)
async def delete_agent(agent_code: str, request: Request) -> None:
    """删除智能体：已上架转删除审批，未上架直接真删（对齐原平台）。"""
    await delete_agent_with_review(agent_code, operator=_operator(request))


@router.post("/{source_agent_code}/copy")
async def copy_agent_with_generated_code(
    source_agent_code: str,
    request: Request,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """复制为新智能体；未显式指定 agent_code 时由平台按名称与目标场景生成。"""
    await _require_owner(source_agent_code, request)
    operator = _operator(request)
    body = payload or {}
    scene_code = await _copy_scene_code(body, source_agent_code)
    name = str(body.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name is required")

    overrides = _sdk_payload(body, scene_code)
    overrides.pop("agent_code", None)
    explicit = str(body.get("agent_code") or "").strip()
    if explicit:
        new_code = _agent_code(explicit)
        return await _copy_agent(
            source_agent_code, new_code, overrides, scene_code, operator=operator
        )

    for attempt in range(3):
        new_code = generated_agent_code(name, scene_code)
        try:
            result = await _copy_agent(
                source_agent_code, new_code, overrides, scene_code, operator=operator
            )
        except HTTPException as exc:
            if exc.status_code == 409 and attempt < 2:
                continue
            raise
        return result
    raise HTTPException(status_code=409, detail="agent_code 生成冲突，请重试")


async def _copy_agent(
    source_agent_code: str,
    new_agent_code: str,
    overrides: dict[str, Any],
    scene_code: str,
    *,
    operator: str | None = None,
) -> dict[str, Any]:
    try:
        result = await _service().copy_agent(
            source_agent_code, new_agent_code, overrides, operator=operator
        )
    except ManageClientError as exc:
        if exc.status_code == 409:
            raise HTTPException(
                status_code=409, detail=f"agent_code 已存在：{new_agent_code}"
            ) from exc
        raise _as_http_error(exc) from exc
    except AgentServiceError as exc:
        raise _as_http_error(exc) from exc
    await _after_create(new_agent_code, scene_code, operator)
    return result


@router.post("/{source_agent_code}/copy/{new_agent_code}")
async def copy_agent(
    source_agent_code: str,
    new_agent_code: str,
    request: Request,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """复制智能体；携带 scene_code 时归入该场景并起一条全新版本线。

    副本是新身份，版本从 vYYYYMMDD.1 重新起算；原智能体及其历史不受影响。
    未携带 scene_code 时副本归无归属作用域，任意场景均可绑定其版本。
    """
    body = payload or {}
    await _require_owner(source_agent_code, request)
    scene_code = await _copy_scene_code(body, source_agent_code)
    new_code = _agent_code(new_agent_code)
    overrides = _sdk_payload(body, scene_code)
    overrides.pop("agent_code", None)
    return await _copy_agent(
        source_agent_code,
        new_code,
        overrides,
        scene_code,
        operator=_operator(request),
    )
