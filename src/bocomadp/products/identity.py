"""平台侧用户/角色体系（SDK 无此能力，借鉴原平台 role_store/user_directory）。

原平台前端通过 /users/query 与 /agent/market/my-role 获取身份与角色，
当前 SDK 只解析请求头不做角色管理，故由平台承接。

审核人名单（reviewer 角色）落 platform_reviewers：一行一个工号，未配置时
冷启动放入本地默认管理员 admin；末位保护保证至少保留一人。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Request

from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api", tags=["platform-identity"])
USERS = "users"
ROLES = "roles"
REVIEWERS = "reviewers"
REVIEWER_ROLE = "reviewer"
DEFAULT_USER = "admin"


def current_user(request: Request | None = None, fallback: str = DEFAULT_USER) -> str:
    """当前操作人：优先取 X-User-ID 请求头，缺省落到调用方给定默认值。

    前端用 ``encodeURIComponent`` 编码身份头（中文姓名等会变成百分号串），
    读取时统一还原，避免同一用户在“编码/解码”两种形态下被当成两个人。
    """
    if request is not None:
        raw = (
            request.headers.get("X-User-ID")
            or request.headers.get("userCode")
            or ""
        )
        user_code = unquote(raw).strip()
        if user_code:
            return user_code
    return fallback


async def _reviewer_rows() -> list[dict[str, Any]]:
    return await get_product_repository().list(REVIEWERS)


async def ensure_reviewers() -> None:
    """冷启动种子：名单为空时放入本地默认管理员，避免审核入口无人可用。"""
    repository = get_product_repository()
    if await repository.list(REVIEWERS):
        return
    await repository.insert(
        REVIEWERS,
        {
            "id": new_id(),
            "user_id": DEFAULT_USER,
            "payload": {},
            "created_at": now_iso(),
            "updated_at": now_iso(),
        },
    )


async def is_reviewer(user_code: str) -> bool:
    await ensure_reviewers()
    records = await get_product_repository().list(
        REVIEWERS, filters={"user_id": user_code}
    )
    return bool(records)


async def require_reviewer(request: Request) -> str:
    """审批侧公共前置：仅 reviewer 角色可执行，普通用户一律 403。"""
    user_code = current_user(request)
    if not await is_reviewer(user_code):
        raise HTTPException(
            status_code=403,
            detail="只有审批人（reviewer 角色）可以执行审批操作。",
        )
    return user_code


def _reviewer_ids(payload: dict[str, Any]) -> list[str]:
    raw = payload.get("user_ids")
    if raw is None:
        raw = payload.get("reviewers")
    items = raw or []
    ids: list[str] = []
    for item in items:
        value = item.get("user_id") if isinstance(item, dict) else item
        text = str(value or "").strip()
        if text and text not in ids:
            ids.append(text)
    return ids


async def _user_roles(user_code: str) -> list[str]:
    if await is_reviewer(user_code):
        return [REVIEWER_ROLE]
    records = await get_product_repository().list(ROLES, filters={"user_id": user_code})
    if records:
        roles = (records[0].get("payload") or {}).get("roles")
        if isinstance(roles, list) and roles:
            return [str(role) for role in roles]
    return ["user"]


async def _get_or_create_user(user_code: str) -> dict[str, Any]:
    repository = get_product_repository()
    records = await repository.list(USERS, filters={"user_id": user_code})
    if records:
        return records[0]
    record = {
        "id": new_id(),
        "user_id": user_code,
        "payload": {
            "userCode": user_code,
            "loginName": user_code,
            "userName": user_code,
        },
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await repository.insert(USERS, record)
    return record


@router.get("/users/query")
async def query_user(
    userCode: str | None = None, loginName: str | None = None
) -> dict[str, Any]:
    code = (userCode or loginName or DEFAULT_USER).strip()
    record = await _get_or_create_user(code)
    payload = record.get("payload") or {}
    return {
        "userCode": payload.get("userCode", code),
        "loginName": payload.get("loginName", code),
        "userName": payload.get("userName", code),
        "roles": await _user_roles(code),
    }


@router.get("/agent/market/my-role")
async def my_role(request: Request, userCode: str | None = None) -> dict[str, Any]:
    """当前用户角色自检：header X-User-ID 优先，其次 query userCode。"""
    code = current_user(request, fallback=(userCode or DEFAULT_USER).strip())
    roles = await _user_roles(code)
    return {"role": roles[0], "roles": roles}


async def _reviewers_response() -> dict[str, Any]:
    rows = await _reviewer_rows()
    items = [{"user_id": row["user_id"]} for row in rows]
    return {"reviewers": items, "total": len(items)}


@router.get("/agent/market/reviewers")
async def get_reviewers(request: Request) -> dict[str, Any]:
    await require_reviewer(request)
    await ensure_reviewers()
    return await _reviewers_response()


@router.put("/agent/market/reviewers")
async def set_reviewers(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    await require_reviewer(request)
    ids = _reviewer_ids(payload)
    if not ids:
        raise HTTPException(status_code=409, detail="至少保留一个审批人")
    repository = get_product_repository()
    existing = {row["user_id"]: row for row in await repository.list(REVIEWERS)}
    for uid in ids:
        if uid not in existing:
            await repository.insert(
                REVIEWERS,
                {
                    "id": new_id(),
                    "user_id": uid,
                    "payload": {},
                    "created_at": now_iso(),
                    "updated_at": now_iso(),
                },
            )
    for uid, row in existing.items():
        if uid not in ids:
            await repository.delete(REVIEWERS, row["id"])
    return await _reviewers_response()


@router.delete("/agent/market/reviewers/{uid}")
async def delete_reviewer(uid: str, request: Request) -> dict[str, Any]:
    await require_reviewer(request)
    repository = get_product_repository()
    rows = await repository.list(REVIEWERS, filters={"user_id": uid})
    if not rows:
        raise HTTPException(status_code=404, detail="审批人不存在")
    if len(await repository.list(REVIEWERS)) <= 1:
        raise HTTPException(status_code=409, detail="至少保留一个审批人")
    await repository.delete(REVIEWERS, rows[0]["id"])
    return {"success": True}
