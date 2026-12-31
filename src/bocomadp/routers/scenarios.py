"""平台场景接入路由（通用，不含场景业务）。

场景后端通过本路由申请「业务场景码 → 固定 agent_code」绑定并记录首个版本。
生产路径由 PlatformRepository 保证身份/版本/绑定单事务提交。
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field

from ..config import SdkAdapterSettings
from ..products.identity import platform_router
from ..products.prompt_templates import (
    DEFAULT_TEMPLATE_ID,
    PromptTemplateError,
    bind_agent_prompt_template,
    default_scene_prompt,
    get_prompt_template,
    validate_and_compose,
)
from ..products.store import get_product_repository
from ..identity import parse_sdk_identity
from ..scenarios import NamingError, assert_no_version_suffix, scene_lock
from ..scenarios.naming import scene_agent_code
from ..sdk.manage_client import ManageClient, ManageClientError
from ..storage import get_repository
from ..versions import AgentVersionService, AgentVersionServiceError

router = platform_router(prefix="/platform/scenes", tags=["platform-scenes"])


def _service() -> AgentVersionService:
    return AgentVersionService(
        ManageClient(SdkAdapterSettings.from_env()),
        get_repository(),
    )


class SceneAgentRequest(BaseModel):
    name: str = Field(..., description="智能体展示名")
    agent_code: str | None = Field(
        default=None, description="可选；缺省按 <scene>_<name> 生成"
    )


class SceneAgentResponse(BaseModel):
    scene_code: str
    agent_code: str
    sdk_agent_id: str | None = None
    version_no: str | None = None
    created: bool


def _as_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ManageClientError):
        return HTTPException(status_code=502, detail=exc.detail)
    raise exc


@router.get("/{scene_code}")
async def get_scene(scene_code: str) -> dict[str, Any]:
    service = _service()
    bindings = await service.current(scene_code)
    if not bindings:
        raise HTTPException(status_code=404, detail="scene not registered")
    return {"items": bindings}


@router.post("/{scene_code}/agent", response_model=SceneAgentResponse)
async def ensure_scene_agent(
    scene_code: str, payload: SceneAgentRequest
) -> SceneAgentResponse:
    """幂等申请场景专用智能体并记录首个版本。

    并发安全：
    - 进程内按 scene_code 加锁，保证检查/创建/绑定原子；
    - 多副本下由 SDK agent_code 唯一约束兜底，409 视为已创建并复用；
    - 数据库主键与唯一约束保证绑定与身份映射不重复。
    """
    with scene_lock(scene_code):
        service = _service()
        try:
            agent_code = payload.agent_code or scene_agent_code(scene_code, payload.name)
            assert_no_version_suffix(agent_code)
        except NamingError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        existing = await service.binding(scene_code, agent_code)
        if existing is not None:
            identity = await service.repository.get_identity(agent_code)
            return SceneAgentResponse(
                scene_code=scene_code,
                agent_code=agent_code,
                sdk_agent_id=(identity or {}).get("sdk_agent_id"),
                version_no=existing.get("version_no"),
                created=False,
            )

        agent_payload: dict[str, Any] = {
            "agent_code": agent_code,
            "name": payload.name,
            "scene_code": scene_code,
        }
        repo = get_product_repository()
        try:
            template = await get_prompt_template(
                DEFAULT_TEMPLATE_ID, repository=repo
            )
            agent_payload["system_prompt"] = validate_and_compose(
                template, default_scene_prompt(payload.name, scene_code)
            )
        except PromptTemplateError as exc:
            raise HTTPException(status_code=422, detail=exc.as_detail()) from exc

        client = service.client
        try:
            created = await client.create_resource("agents", agent_payload)
            created_code, sdk_agent_id = parse_sdk_identity(created, agent_code)
            agent_code = created_code
        except ManageClientError as exc:
            if exc.status_code != 409:
                raise _as_http_error(exc) from exc
            # 多副本并发下另一进程已创建：从 SDK 读取真实身份后复用。
            try:
                profile = await client.get_agent(agent_code)
            except ManageClientError as profile_exc:
                raise _as_http_error(profile_exc) from profile_exc
            agent_code, sdk_agent_id = parse_sdk_identity(profile, agent_code)

        if sdk_agent_id is None:
            raise HTTPException(
                status_code=502, detail="SDK 未返回合法 32 位标识"
            )

        try:
            result = await service.register(
                agent_code,
                sdk_agent_id,
                payload.name,
                scene_code=scene_code,
            )
        except AgentVersionServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        await bind_agent_prompt_template(
            agent_code,
            DEFAULT_TEMPLATE_ID,
            user_id="",
            repository=repo,
        )

        return SceneAgentResponse(
            scene_code=scene_code,
            agent_code=agent_code,
            sdk_agent_id=sdk_agent_id,
            version_no=result.get("version_no"),
            created=True,
        )
