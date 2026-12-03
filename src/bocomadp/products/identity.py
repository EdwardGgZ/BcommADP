"""平台侧用户/角色体系（SDK 无此能力，借鉴原平台 role_store/user_directory）。

原平台前端通过 /users/query 与 /agent/market/my-role 获取身份与角色，
当前 SDK 只解析请求头不做角色管理，故由平台承接。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api", tags=["platform-identity"])
USERS = "users"
ROLES = "roles"
REVIEWERS = "reviewers"


async def _get_or_create_user(user_code: str) -> dict[str, Any]:
    repo = get_product_repository()
    records = await repo.list(USERS, filters={"user_id": user_code})
    if records:
        return records[0]
    record = {
        "id": new_id(),
        "user_id": user_code,
        "payload": {
            "userCode": user_code,
            "loginName": user_code,
            "userName": user_code,
            "roles": ["user"],
        },
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await repo.insert(USERS, record)
    return record


@router.get("/users/query")
async def query_user(
    userCode: str | None = None, loginName: str | None = None
) -> dict[str, Any]:
    code = userCode or loginName or "admin"
    record = await _get_or_create_user(code)
    payload = record.get("payload") or {}
    return {
        "userCode": payload.get("userCode", code),
        "loginName": payload.get("loginName", code),
        "userName": payload.get("userName", code),
        "roles": payload.get("roles", ["user"]),
    }


async def get_user_role(user_code: str) -> dict[str, Any]:
    repo = get_product_repository()
    records = await repo.list(ROLES, filters={"user_id": user_code})
    if records:
        data = records[0].get("payload") or {}
        return {
            "role": data.get("role", "user"),
            "roles": data.get("roles", ["user"]),
        }
    # 默认管理员：本地开发环境无真实权限源
    return {"role": "admin", "roles": ["admin"]}


@router.get("/agent/market/my-role")
async def my_role(userCode: str = "admin") -> dict[str, Any]:
    return await get_user_role(userCode)


@router.put("/agent/market/reviewers")
async def set_reviewers(payload: dict[str, Any]) -> dict[str, Any]:
    user_code = str(payload.get("user_id") or payload.get("userCode") or "admin")
    repo = get_product_repository()
    records = await repo.list(REVIEWERS, filters={"user_id": user_code})
    data = {
        "userCode": user_code,
        "reviewers": payload.get("reviewers") or [],
        "updated_at": now_iso(),
    }
    if records:
        updated = await repo.update(REVIEWERS, records[0]["id"], {"payload": data})
        return updated or data
    await repo.insert(REVIEWERS, {
        "id": new_id(),
        "user_id": user_code,
        "payload": data,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    })
    return data


@router.get("/agent/market/reviewers")
async def get_reviewers(userCode: str = "admin") -> dict[str, Any]:
    repo = get_product_repository()
    records = await repo.list(REVIEWERS, filters={"user_id": userCode})
    if not records:
        return {"reviewers": []}
    return {"reviewers": (records[0].get("payload") or {}).get("reviewers", [])}


@router.delete("/agent/market/reviewers/{uid}")
async def delete_reviewer(uid: str) -> dict[str, Any]:
    repo = get_product_repository()
    for record in await repo.list(REVIEWERS):
        reviewers = list((record.get("payload") or {}).get("reviewers") or [])
        if uid in reviewers:
            reviewers.remove(uid)
            await repo.update(
                REVIEWERS, record["id"],
                {"payload": {"reviewers": reviewers, "updated_at": now_iso()}},
            )
    return {"success": True}
