"""平台场景接入路由（通用，不含场景业务）。

场景后端通过本路由申请「业务场景码 → 固定 agent_id」绑定并记录首个版本。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..config import SdkAdapterSettings
from ..scenarios import NamingError, assert_no_version_suffix, scene_lock
from ..scenarios.registry import SceneRegistry
from ..sdk.manage_client import ManageClient, ManageClientError
from ..versions import AgentVersionService, AgentVersionServiceError, VersionStore

router = APIRouter(prefix="/platform/scenes", tags=["platform-scenes"])

DEFAULT_REGISTRY = SceneRegistry()
DEFAULT_VERSION_STORE = VersionStore()


def _version_service() -> AgentVersionService:
    return AgentVersionService(
        ManageClient(SdkAdapterSettings.from_env()),
        DEFAULT_VERSION_STORE,
        DEFAULT_REGISTRY,
    )


class SceneAgentRequest(BaseModel):
    agent_code: str = Field(..., description="SDK agent_code，等于平台对外 agent_id")
    name: str = Field(..., description="智能体展示名")
    scene_code: str | None = Field(default=None, description="写入 agent 配置的 ELLM 场景码")


class SceneAgentResponse(BaseModel):
    scene_code: str
    agent_id: str
    version_no: str | None = None
    created: bool


def _as_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ManageClientError):
        return HTTPException(status_code=502, detail=exc.detail)
    raise exc


@router.get("/{scene_code}")
async def get_scene(scene_code: str) -> dict[str, Any]:
    binding = DEFAULT_REGISTRY.get(scene_code)
    if binding is None:
        raise HTTPException(status_code=404, detail="scene not registered")
    return binding


@router.post("/{scene_code}/agent", response_model=SceneAgentResponse)
async def ensure_scene_agent(
    scene_code: str, payload: SceneAgentRequest
) -> SceneAgentResponse:
    """幂等申请场景专用智能体并记录首个版本。

    并发安全：
    - 进程内按 scene_code 加锁，保证检查/创建/绑定原子；
    - 多副本下由 SDK agent_code 唯一约束兜底，409 视为已创建并复用。
    """
    with scene_lock(scene_code):
        existing = DEFAULT_REGISTRY.get(scene_code)
        if existing is not None:
            return SceneAgentResponse(
                scene_code=scene_code,
                agent_id=existing["agent_id"],
                version_no=existing.get("version_no"),
                created=False,
            )

        try:
            assert_no_version_suffix(payload.agent_code)
        except NamingError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        agent_payload: dict[str, Any] = {
            "agent_code": payload.agent_code,
            "name": payload.name,
        }
        if payload.scene_code:
            agent_payload["scene_code"] = payload.scene_code

        client = ManageClient(SdkAdapterSettings.from_env())
        try:
            created = await client.create_resource("agents", agent_payload)
            agent_id = str(
                created.get("agent_code")
                or created.get("agent_id")
                or payload.agent_code
            )
        except ManageClientError as exc:
            if exc.status_code != 409:
                raise _as_http_error(exc) from exc
            # 多副本并发下另一进程已创建：复用同一 agent_code。
            # 注：本地 JSON 版本表不跨进程共享，生产应替换为业务库以彻底去重。
            agent_id = payload.agent_code

        try:
            version = await _version_service().record(
                agent_id,
                {"agent_code": agent_id, "name": payload.name},
                scene_code=scene_code,
            )
        except AgentVersionServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        return SceneAgentResponse(
            scene_code=scene_code,
            agent_id=agent_id,
            version_no=version["version_no"],
            created=True,
        )
