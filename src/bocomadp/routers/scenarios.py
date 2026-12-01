"""平台场景接入路由（通用，不含场景业务）。

场景后端通过 HTTP 调用本路由申请并获取「业务场景码 → 固定 agent_id」绑定。
Agent 本身通过 SDK manage API 创建，配置真源仍在 SDK 侧。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..config import SdkAdapterSettings
from ..scenarios.registry import SceneRegistry
from ..sdk.manage_client import ManageClient, ManageClientError

router = APIRouter(prefix="/platform/scenes", tags=["platform-scenes"])

DEFAULT_REGISTRY = SceneRegistry()


class SceneAgentRequest(BaseModel):
    agent_code: str = Field(..., description="SDK agent_code，等于平台对外 agent_id")
    name: str = Field(..., description="智能体展示名")
    scene_code: str | None = Field(default=None, description="写入 agent 配置的 ELLM 场景码")


class SceneAgentResponse(BaseModel):
    scene_code: str
    agent_id: str
    created: bool


def _as_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ManageClientError):
        return HTTPException(status_code=502, detail=exc.detail)
    raise exc


@router.get("/{scene_code}")
async def get_scene(scene_code: str) -> dict[str, Any]:
    record = DEFAULT_REGISTRY.get(scene_code)
    if record is None:
        raise HTTPException(status_code=404, detail="scene not registered")
    return record


@router.post("/{scene_code}/agent", response_model=SceneAgentResponse)
async def ensure_scene_agent(
    scene_code: str, payload: SceneAgentRequest
) -> SceneAgentResponse:
    """幂等申请场景专用智能体。

    - 已绑定：直接返回，不重复创建；
    - 未绑定：通过 SDK manage API 创建，写入平台绑定。
    """
    existing = DEFAULT_REGISTRY.get(scene_code)
    if existing is not None:
        return SceneAgentResponse(
            scene_code=scene_code,
            agent_id=existing["agent_id"],
            created=False,
        )

    agent_payload: dict[str, Any] = {
        "agent_code": payload.agent_code,
        "name": payload.name,
    }
    if payload.scene_code:
        agent_payload["scene_code"] = payload.scene_code

    client = ManageClient(SdkAdapterSettings.from_env())
    try:
        created = await client.create_resource("agents", agent_payload)
    except ManageClientError as exc:
        raise _as_http_error(exc) from exc

    agent_id = str(
        created.get("agent_code") or created.get("agent_id") or payload.agent_code
    )
    record = {"scene_code": scene_code, "agent_id": agent_id}
    DEFAULT_REGISTRY.bind(scene_code, record)
    return SceneAgentResponse(scene_code=scene_code, agent_id=agent_id, created=True)
