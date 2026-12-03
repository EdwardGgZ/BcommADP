"""平台侧团队协同管理（SDK 无管理资源，运行期策略在 SDK）。

SDK 有 supervisor/graph 等执行策略，但没有团队成员/config/mode/handoff
的管理资源。本模块只管配置，执行仍由 SDK 的编排策略承担。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api/agents", tags=["platform-team"])
TEAMS = "teams"
MEMBERS = "team_members"

DEFAULT_CONFIG = {
    "mode": "normal",
    "members": [],
    "handoff": {"steps": [], "enabled": False},
}


def _view(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "agent_id": record.get("agent_id", ""),
        **(record.get("payload") or {}),
    }


async def _get_team(agent_id: str) -> dict[str, Any]:
    records = await get_product_repository().list(TEAMS, filters={"agent_id": agent_id})
    if records:
        return records[0]
    record = {
        "id": new_id(),
        "user_id": "admin",
        "agent_id": agent_id,
        "payload": dict(DEFAULT_CONFIG),
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(TEAMS, record)
    return record


@router.get("/{agent_id}/team/config")
async def get_team_config(agent_id: str) -> dict[str, Any]:
    return _view(await _get_team(agent_id))


@router.put("/{agent_id}/team/config")
async def update_team_config(
    agent_id: str, payload: dict[str, Any]
) -> dict[str, Any]:
    repo = get_product_repository()
    team = await _get_team(agent_id)
    data = dict(team.get("payload") or {})
    data.update(payload)
    updated = await repo.update(TEAMS, team["id"], {"payload": data})
    return _view(updated or team)


@router.get("/{agent_id}/team/mode")
async def get_team_mode(agent_id: str) -> dict[str, Any]:
    team = await _get_team(agent_id)
    return {"mode": (team.get("payload") or {}).get("mode", "normal")}


@router.put("/{agent_id}/team/mode")
async def set_team_mode(agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    repo = get_product_repository()
    team = await _get_team(agent_id)
    data = dict(team.get("payload") or {})
    data["mode"] = payload.get("mode", "normal")
    updated = await repo.update(TEAMS, team["id"], {"payload": data})
    return {"mode": (updated or team)["payload"]["mode"]}


@router.get("/{agent_id}/team/handoff")
async def get_handoff(agent_id: str) -> dict[str, Any]:
    team = await _get_team(agent_id)
    return (team.get("payload") or {}).get("handoff") or {"steps": [], "enabled": False}


@router.put("/{agent_id}/team/handoff")
async def edit_handoff(agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    repo = get_product_repository()
    team = await _get_team(agent_id)
    data = dict(team.get("payload") or {})
    data["handoff"] = payload
    await repo.update(TEAMS, team["id"], {"payload": data})
    return payload


@router.get("/{agent_id}/team/members")
async def list_members(agent_id: str) -> dict[str, Any]:
    records = await get_product_repository().list(
        MEMBERS, filters={"agent_id": agent_id}
    )
    return {"items": [_view(r) for r in records], "total": len(records)}


@router.post("/{agent_id}/team/members", status_code=201)
async def invite_member(agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    record = {
        "id": new_id(),
        "user_id": str(payload.get("user_id") or "admin"),
        "agent_id": agent_id,
        "payload": payload,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(MEMBERS, record)
    return _view(record)


@router.delete("/{agent_id}/team/members/{member_id}", status_code=204)
async def delete_member(agent_id: str, member_id: str) -> None:
    if not await get_product_repository().delete(MEMBERS, member_id):
        raise HTTPException(status_code=404, detail="member not found")


@router.get("/{agent_id}/team/workflow")
async def get_workflow(agent_id: str) -> dict[str, Any]:
    team = await _get_team(agent_id)
    return (team.get("payload") or {}).get("workflow") or {"nodes": [], "edges": []}


@router.post("/{agent_id}/team/workflow/cancel")
async def cancel_workflow(agent_id: str) -> dict[str, Any]:
    return {"success": True, "agent_id": agent_id}
