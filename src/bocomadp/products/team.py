"""平台侧团队协同管理（SDK 无管理资源，运行期策略在 SDK）。

SDK 有 supervisor/graph 等执行策略，但没有团队成员/config/mode/handoff
的管理资源。本模块只管配置，执行仍由 SDK 的编排策略承担。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from ..config import SdkAdapterSettings
from ..ids import InvalidAgentCodeError, normalize_agent_code
from ..sdk.manage_client import ManageClient, ManageClientError
from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api/agents", tags=["platform-team"])
TEAMS = "teams"
MEMBERS = "team_members"

# 成员来源：self_built 为团队内新建（移除即删除该智能体），
# invited 为从已有智能体中邀请（移除只解绑，不影响智能体本身）。
SELF_BUILT = "self_built"
INVITED = "invited"

DEFAULT_CONFIG = {
    "mode": "normal",
    "members": [],
    "handoff": {"steps": [], "enabled": False},
}


def _client() -> ManageClient:
    return ManageClient(SdkAdapterSettings.from_env())


def _view(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "agent_code": record.get("agent_code", ""),
        **(record.get("payload") or {}),
    }


async def _agent_index() -> dict[str, dict[str, Any]]:
    """按 agent_code 索引 SDK 智能体，用于补齐成员展示字段。"""
    try:
        response = await _client().list_agents(limit=1000)
    except ManageClientError as exc:
        raise HTTPException(status_code=502, detail=exc.detail) from exc
    items = response.get("items") if isinstance(response, dict) else None
    return {
        str(item.get("agentCode")): item
        for item in items or []
        if isinstance(item, dict) and item.get("agentCode")
    }


def _member_view(
    record: dict[str, Any], index: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    payload = record.get("payload") or {}
    member_code = str(payload.get("member_agent_code") or "")
    profile = index.get(member_code) or {}
    return {
        "id": record["id"],
        "team_agent_code": record.get("agent_code", ""),
        "member_agent_code": member_code,
        "origin": payload.get("origin") or INVITED,
        "name": str(profile.get("agentName") or member_code),
        "description": str(profile.get("description") or ""),
        "system_prompt": str(profile.get("systemPrompt") or ""),
        "model_name": str(profile.get("modelName") or ""),
    }



async def _get_team(agent_code: str) -> dict[str, Any]:
    records = await get_product_repository().list(TEAMS, filters={"agent_code": agent_code})
    if records:
        return records[0]
    record = {
        "id": new_id(),
        "user_id": "admin",
        "agent_code": agent_code,
        "payload": dict(DEFAULT_CONFIG),
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(TEAMS, record)
    return record


@router.get("/{agent_code}/team/config")
async def get_team_config(agent_code: str) -> dict[str, Any]:
    return _view(await _get_team(agent_code))


@router.put("/{agent_code}/team/config")
async def update_team_config(
    agent_code: str, payload: dict[str, Any]
) -> dict[str, Any]:
    repo = get_product_repository()
    team = await _get_team(agent_code)
    data = dict(team.get("payload") or {})
    data.update(payload)
    updated = await repo.update(TEAMS, team["id"], {"payload": data})
    return _view(updated or team)


@router.get("/{agent_code}/team/mode")
async def get_team_mode(agent_code: str) -> dict[str, Any]:
    team = await _get_team(agent_code)
    return {"mode": (team.get("payload") or {}).get("mode", "normal")}


@router.put("/{agent_code}/team/mode")
async def set_team_mode(agent_code: str, payload: dict[str, Any]) -> dict[str, Any]:
    repo = get_product_repository()
    team = await _get_team(agent_code)
    data = dict(team.get("payload") or {})
    data["mode"] = payload.get("mode", "normal")
    updated = await repo.update(TEAMS, team["id"], {"payload": data})
    return {"mode": (updated or team)["payload"]["mode"]}


@router.get("/{agent_code}/team/handoff")
async def get_handoff(agent_code: str) -> dict[str, Any]:
    team = await _get_team(agent_code)
    return (team.get("payload") or {}).get("handoff") or {"steps": [], "enabled": False}


@router.put("/{agent_code}/team/handoff")
async def edit_handoff(agent_code: str, payload: dict[str, Any]) -> dict[str, Any]:
    repo = get_product_repository()
    team = await _get_team(agent_code)
    data = dict(team.get("payload") or {})
    data["handoff"] = payload
    await repo.update(TEAMS, team["id"], {"payload": data})
    return payload


@router.get("/{agent_code}/team/members")
async def list_members(agent_code: str) -> dict[str, Any]:
    records = await get_product_repository().list(
        MEMBERS, filters={"agent_code": agent_code}
    )
    index = await _agent_index()
    items = [_member_view(record, index) for record in records]
    return {"items": items, "total": len(items)}


@router.post("/{agent_code}/team/members", status_code=201)
async def invite_member(agent_code: str, payload: dict[str, Any]) -> dict[str, Any]:
    """把已有智能体加入团队；同团队同一成员只允许一条记录。"""
    try:
        member_code = normalize_agent_code(payload.get("member_agent_code"))
    except InvalidAgentCodeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if member_code == agent_code:
        raise HTTPException(status_code=400, detail="团队不能把自己加为成员")
    origin = payload.get("origin") if payload.get("origin") in {SELF_BUILT, INVITED} else INVITED

    repository = get_product_repository()
    index = await _agent_index()
    if member_code not in index:
        raise HTTPException(status_code=404, detail=f"成员智能体不存在：{member_code}")
    existing = await repository.list(MEMBERS, filters={"agent_code": agent_code})
    for record in existing:
        if (record.get("payload") or {}).get("member_agent_code") == member_code:
            raise HTTPException(status_code=409, detail=f"成员已存在：{member_code}")

    record = {
        "id": new_id(),
        "user_id": str(payload.get("user_id") or "admin"),
        "agent_code": agent_code,
        "payload": {"member_agent_code": member_code, "origin": origin},
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await repository.insert(MEMBERS, record)
    return _member_view(record, index)


@router.delete("/{agent_code}/team/members/{member_id}", status_code=204)
async def delete_member(agent_code: str, member_id: str) -> None:
    repository = get_product_repository()
    record = await repository.get(MEMBERS, member_id)
    if record is None or record.get("agent_code") != agent_code:
        raise HTTPException(status_code=404, detail="member not found")
    await repository.delete(MEMBERS, member_id)


@router.get("/{agent_code}/team/workflow")
async def get_workflow(agent_code: str) -> dict[str, Any]:
    team = await _get_team(agent_code)
    return (team.get("payload") or {}).get("workflow") or {"nodes": [], "edges": []}


@router.post("/{agent_code}/team/workflow/cancel")
async def cancel_workflow(agent_code: str) -> dict[str, Any]:
    return {"success": True, "agent_code": agent_code}
