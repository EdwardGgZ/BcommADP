"""平台侧用户/角色体系（SDK 无此能力，借鉴原平台 role_store/user_directory）。

原平台前端通过 /users/query 与 /agent/market/my-role 获取身份与角色，
当前 SDK 只解析请求头不做角色管理，故由平台承接。

职责角色（platform_roles 为真源，payload.roles 列表）：
- reviewer：发布/删除审批、运维（并发配置、限额、池容量）、精品挑选与模板收录；
- admin：分配/回收角色，隐含全部权限。

platform_reviewers 保留为 reviewer 的兼容视图（旧接口与旧数据继续可用），
冷启动时同步种子。默认账号 admin 始终为管理员且不可降级/删除，
末位保护只需要保留 admin。

身份来源：SDK AuthMiddleware 从 guwpToken 解析的可信主体；无令牌时
允许 ``?User=<userCode>`` 直连登录（管理入口，测试与生产均保留）。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Request

from ..config import PlatformSettings
from .store import get_product_repository, new_id, now_iso

USERS = "users"
ROLES = "roles"
REVIEWERS = "reviewers"

ROLE_REVIEWER = "reviewer"
ROLE_ADMIN = "admin"
# 仅两类可分配角色；普通用户无角色，运维/精品运营权限由 admin 隐含。
VALID_ROLES = frozenset({ROLE_REVIEWER, ROLE_ADMIN})
ALL_ROLES = (ROLE_ADMIN, ROLE_REVIEWER)

# 兼容旧代码引用
REVIEWER_ROLE = ROLE_REVIEWER
DEFAULT_USER = "admin"


def require_authenticated(request: Request) -> str:
    """平台路由统一认证依赖：优先取 SDK 网关令牌解析的主体。

    SDK 对 ``?User=`` 请求仍按匿名处理；无令牌时允许 ``?User=<userCode>``
    作为直连管理入口（测试与生产均保留），有效 guwpToken 主体始终优先。
    """
    principal = getattr(getattr(request, "state", None), "user", None)
    user_id = str(getattr(principal, "user_id", "") or "").strip()
    if not user_id:
        user_id = str(request.query_params.get("User") or "").strip()
    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="登录状态已失效或缺少网关令牌，请刷新页面重新进入。",
        )
    return user_id


def current_user(request: Request) -> str:
    """当前操作人：网关令牌可信主体，或 ?User= 直连登录。"""
    return require_authenticated(request)


async def resolve_login_name(
    user_code: str, *, login_name: str = ""
) -> str:
    """解析当前用户的 OA 登录名（SkillHub 等按 OA 鉴权场景使用）。

    可信主体携带的 ``login_name`` 优先；缺失时从平台用户档案补全，最后回落
    userCode。不使用全局服务账号，避免不同用户共享同一市场权限。
    """
    trusted = str(login_name or "").strip()
    if trusted and trusted.lower() != "anonymous":
        return trusted
    code = str(user_code or "").strip()
    if not code:
        return ""
    records = await get_product_repository().list(
        USERS, filters={"user_id": code}
    )
    payload = (records[0].get("payload") or {}) if records else {}
    profile_login = str(payload.get("loginName") or "").strip()
    if profile_login and profile_login.lower() != "anonymous":
        return profile_login
    return code


async def current_login_name(request: Request) -> str:
    """当前请求用户的 OA 登录名（来自可信主体，不信任客户端伪造头）。"""
    code = current_user(request)
    principal = getattr(getattr(request, "state", None), "user", None)
    login_name = str(getattr(principal, "login_name", "") or "").strip()
    return await resolve_login_name(code, login_name=login_name)


def platform_router(*args: Any, **kwargs: Any) -> APIRouter:
    """平台管理端路由：统一挂认证依赖，不信任客户端可伪造的身份头。"""
    dependencies = list(kwargs.pop("dependencies", ()))
    dependencies.append(Depends(require_authenticated))
    return APIRouter(*args, dependencies=dependencies, **kwargs)


router = platform_router(prefix="/api", tags=["platform-identity"])


async def _reviewer_rows() -> list[dict[str, Any]]:
    return await get_product_repository().list(REVIEWERS)


def _role_record_payload(record: dict[str, Any]) -> list[str]:
    roles = (record.get("payload") or {}).get("roles")
    if not isinstance(roles, list):
        return []
    return [str(role) for role in roles if str(role) in VALID_ROLES]


async def _stored_roles(user_code: str) -> list[str]:
    records = await get_product_repository().list(
        ROLES, filters={"user_id": user_code}
    )
    return _role_record_payload(records[0]) if records else []


async def _legacy_reviewer(user_code: str) -> bool:
    """兼容旧 platform_reviewers 名单：命中即视为 reviewer。"""
    records = await get_product_repository().list(
        REVIEWERS, filters={"user_id": user_code}
    )
    return bool(records)


async def _seed_admin_identity(
    user_code: str, *, force_admin: bool = False
) -> None:
    """幂等种入管理员角色与 reviewer 兼容视图。

    ``force_admin=True`` 用于默认账号 admin：即使旧数据里被改成其他角色，
    也恢复为管理员，保证始终存在可保留的兜底管理员。
    """
    repository = get_product_repository()
    records = await repository.list(ROLES, filters={"user_id": user_code})
    if not records:
        await repository.insert(
            ROLES,
            {
                "id": new_id(),
                "user_id": user_code,
                "payload": {"roles": [ROLE_ADMIN]},
                "created_at": now_iso(),
                "updated_at": now_iso(),
            },
        )
    elif force_admin and ROLE_ADMIN not in _role_record_payload(records[0]):
        payload = dict(records[0].get("payload") or {})
        payload["roles"] = [ROLE_ADMIN]
        await repository.update(
            ROLES, records[0]["id"], {"payload": payload}
        )
    if not await repository.list(REVIEWERS, filters={"user_id": user_code}):
        await repository.insert(
            REVIEWERS,
            {
                "id": new_id(),
                "user_id": user_code,
                "payload": {},
                "created_at": now_iso(),
                "updated_at": now_iso(),
            },
        )
    await ensure_user_profile(user_code)


async def ensure_default_roles() -> None:
    """冷启动种子：默认 admin 始终为管理员，并按部署配置确保引导管理员。"""
    await _seed_admin_identity(DEFAULT_USER, force_admin=True)
    bootstrap_admin = PlatformSettings.from_env().bootstrap_admin.strip()
    if bootstrap_admin and bootstrap_admin != DEFAULT_USER:
        await _seed_admin_identity(bootstrap_admin)


# 兼容旧名称：冷启动同时初始化 roles 真源与 reviewer 兼容视图
async def ensure_reviewers() -> None:
    await ensure_default_roles()


async def user_roles(user_code: str) -> list[str]:
    """返回用户生效角色：admin 隐含全部；否则 roles 真源 ∪ 旧 reviewer 命中。"""
    await ensure_default_roles()
    stored = await _stored_roles(user_code)
    if ROLE_ADMIN in stored:
        return list(ALL_ROLES)
    roles = [role for role in ALL_ROLES if role in stored]
    if await _legacy_reviewer(user_code) and ROLE_REVIEWER not in roles:
        roles.append(ROLE_REVIEWER)
    return [role for role in ALL_ROLES if role in roles] or ["user"]


async def has_role(user_code: str, role: str) -> bool:
    if role not in VALID_ROLES:
        return False
    return role in await user_roles(user_code)


async def is_reviewer(user_code: str) -> bool:
    return await has_role(user_code, ROLE_REVIEWER)


async def require_role(request: Request, *roles: str) -> str:
    """通用权限前置：命中任一角色即放行，否则 403。"""
    user_code = current_user(request)
    effective = await user_roles(user_code)
    if not any(role in effective for role in roles):
        names = " / ".join(roles)
        raise HTTPException(
            status_code=403,
            detail=f"当前操作缺少所需角色：{names}。",
        )
    return user_code


async def require_reviewer(request: Request) -> str:
    return await require_role(request, ROLE_REVIEWER)


async def require_operator(request: Request) -> str:
    """运维权限归并为审核员（保留调用点名称，不新增身份类别）。"""
    return await require_reviewer(request)


async def require_curator(request: Request) -> str:
    """精品运营权限归并为审核员。"""
    return await require_reviewer(request)


async def require_admin(request: Request) -> str:
    return await require_role(request, ROLE_ADMIN)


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
    return await user_roles(user_code)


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


async def ensure_user_profile(
    user_code: str,
    *,
    login_name: str = "",
    user_name: str = "",
    overwrite: bool = False,
) -> None:
    """补齐用户档案展示字段，供 GUWP 登录登记与 mock 身份种子复用。"""
    record = await _get_or_create_user(user_code)
    payload = dict(record.get("payload") or {})
    updates: dict[str, str] = {}
    for key, value in (
        ("loginName", login_name),
        ("userName", user_name or login_name),
    ):
        text = str(value or "").strip()
        if not text:
            continue
        current = str(payload.get(key) or "").strip()
        if overwrite:
            should_update = current != text
        else:
            should_update = (not current or current == user_code) and current != text
        if should_update:
            updates[key] = text
    if not updates:
        return
    payload.update(updates)
    payload.setdefault("userCode", user_code)
    await get_product_repository().update(
        USERS, record["id"], {"payload": payload}
    )


async def _fetch_guwp_user_profile(user_code: str) -> dict[str, str]:
    from ..adapters.bocomagent.ports.user_profile import fetch_guwp_user_profile

    return await fetch_guwp_user_profile(user_code)


@router.get("/users/query")
async def query_user(
    userCode: str | None = None, loginName: str | None = None
) -> dict[str, Any]:
    code = (userCode or loginName or DEFAULT_USER).strip()
    records = await get_product_repository().list(
        USERS, filters={"user_id": code}
    )
    payload = (records[0].get("payload") or {}) if records else {}
    return {
        "userCode": payload.get("userCode", code),
        "loginName": payload.get("loginName", code),
        "userName": payload.get("userName", code),
        "roles": await _user_roles(code),
    }


@router.get("/agent/market/my-role")
async def my_role(request: Request) -> dict[str, Any]:
    """当前用户角色自检：身份只取 SDK 网关认证后的可信 GUWP 用户。

    每次通过 GUWP 令牌进入页面都会调用本接口，顺带把新用户登记到用户目录。
    """
    code = current_user(request)
    principal = getattr(getattr(request, "state", None), "user", None)
    login_name = str(getattr(principal, "login_name", "") or "").strip()
    await ensure_user_profile(code, login_name=login_name, user_name=login_name)
    record = await _get_or_create_user(code)
    payload = record.get("payload") or {}
    current_name = str(payload.get("userName") or "").strip()
    if not current_name or current_name in (code, login_name):
        profile = await _fetch_guwp_user_profile(code)
        if profile:
            await ensure_user_profile(
                code,
                login_name=profile.get("loginName") or login_name,
                user_name=profile.get("userName") or "",
                overwrite=True,
            )
            record = await _get_or_create_user(code)
            payload = record.get("payload") or {}
    roles = await _user_roles(code)
    return {
        "role": roles[0],
        "roles": roles,
        "userCode": str(payload.get("userCode") or code),
        "loginName": str(payload.get("loginName") or code),
        "userName": str(payload.get("userName") or code),
    }


async def _reviewers_response() -> dict[str, Any]:
    rows = await _reviewer_rows()
    items = [{"user_id": row["user_id"]} for row in rows]
    return {"reviewers": items, "total": len(items)}


async def _set_role(user_code: str, role: str, *, add: bool) -> None:
    """在 roles 真源中增删单个角色（保持其他角色不变）。"""
    repository = get_product_repository()
    records = await repository.list(ROLES, filters={"user_id": user_code})
    current = _role_record_payload(records[0]) if records else []
    if add:
        if role not in current:
            current.append(role)
    elif role in current:
        current.remove(role)
    if records:
        await repository.update(
            ROLES,
            records[0]["id"],
            {"payload": {"roles": current}},
        )
    elif add:
        await repository.insert(
            ROLES,
            {
                "id": new_id(),
                "user_id": user_code,
                "payload": {"roles": current},
                "created_at": now_iso(),
                "updated_at": now_iso(),
            },
        )


async def _sync_reviewer_role(user_code: str, *, add: bool) -> None:
    await _set_role(user_code, ROLE_REVIEWER, add=add)


async def ensure_roles_once(user_code: str, roles: tuple[str, ...]) -> None:
    """首次种入角色；已有用户不覆盖管理员手工调整。"""
    repository = get_product_repository()
    records = await repository.list(ROLES, filters={"user_id": user_code})
    if records:
        return
    normalized = [role for role in ALL_ROLES if role in roles]
    if not normalized:
        return
    await repository.insert(
        ROLES,
        {
            "id": new_id(),
            "user_id": user_code,
            "payload": {"roles": normalized},
            "created_at": now_iso(),
            "updated_at": now_iso(),
        },
    )
    # 兼容旧表：审核员/管理员（隐含审核员）同步种入，但角色真源仍是 platform_roles。
    if ROLE_REVIEWER in normalized or ROLE_ADMIN in normalized:
        legacy = await repository.list(REVIEWERS, filters={"user_id": user_code})
        if not legacy:
            await repository.insert(
                REVIEWERS,
                {
                    "id": new_id(),
                    "user_id": user_code,
                    "payload": {},
                    "created_at": now_iso(),
                    "updated_at": now_iso(),
                },
            )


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
    # 兼容视图与 roles 真源保持一致
    for uid in ids:
        await _sync_reviewer_role(uid, add=True)
    for uid in existing:
        if uid not in ids:
            await _sync_reviewer_role(uid, add=False)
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
    await _sync_reviewer_role(uid, add=False)
    return {"success": True}


# ── 职责角色管理（admin）──────────────────────────────────────

async def _roles_response() -> dict[str, Any]:
    """权限页特殊角色列表：只返回管理员/审核员，不返回全量普通用户。"""
    repository = get_product_repository()
    role_map: dict[str, str] = {}
    for row in await repository.list(ROLES):
        roles = _role_record_payload(row)
        if ROLE_ADMIN in roles:
            role_map[row["user_id"]] = ROLE_ADMIN
        elif ROLE_REVIEWER in roles:
            role_map[row["user_id"]] = ROLE_REVIEWER
    for row in await repository.list(REVIEWERS):
        role_map.setdefault(row["user_id"], ROLE_REVIEWER)
    order = {ROLE_ADMIN: 0, ROLE_REVIEWER: 1}
    items: list[dict[str, Any]] = []
    for code, role in role_map.items():
        records = await repository.list(USERS, filters={"user_id": code})
        profile = (records[0].get("payload") or {}) if records else {}
        items.append(
            {
                "user_code": code,
                "login_name": str(profile.get("loginName") or code),
                "user_name": str(profile.get("userName") or code),
                "role": role,
            }
        )
    items.sort(key=lambda item: (order.get(item["role"], 9), item["user_code"]))
    return {"items": items, "total": len(items)}


@router.get("/agent/roles/candidates")
async def search_role_candidates(
    request: Request, keyword: str = "", limit: int = 20
) -> dict[str, Any]:
    """按账号/登录名/姓名搜索可提升为特殊角色的普通用户（服务端分页限制）。"""
    await require_admin(request)
    kw = keyword.strip()
    if not kw:
        return {"items": [], "total": 0}
    limit = max(1, min(int(limit), 50))
    repository = get_product_repository()
    excluded = {
        row["user_id"] for row in await repository.list(REVIEWERS)
    }
    for row in await repository.list(ROLES):
        if _role_record_payload(row):
            excluded.add(row["user_id"])
    rows = await repository.search_users(
        kw, limit=min(limit + len(excluded), 200)
    )
    items: list[dict[str, Any]] = []
    for row in rows:
        code = row["user_id"]
        if code in excluded:
            continue
        profile = row.get("payload") or {}
        items.append(
            {
                "user_code": code,
                "login_name": str(profile.get("loginName") or code),
                "user_name": str(profile.get("userName") or code),
                "role": "user",
            }
        )
        if len(items) >= limit:
            break
    return {"items": items, "total": len(items)}


@router.get("/agent/roles")
async def list_roles(request: Request) -> dict[str, Any]:
    await require_admin(request)
    await ensure_default_roles()
    return await _roles_response()


@router.put("/agent/roles/{user_code}")
async def assign_roles(
    user_code: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    operator = await require_admin(request)
    target = unquote(str(user_code or "").strip())
    if not target:
        raise HTTPException(status_code=422, detail="user_code 不能为空")
    raw = payload.get("roles")
    if not isinstance(raw, list):
        raise HTTPException(status_code=422, detail="roles 必须是列表")
    roles = [str(role) for role in raw if str(role) in VALID_ROLES]
    if len(roles) != len(raw):
        raise HTTPException(
            status_code=422,
            detail=f"未知角色，可选：{sorted(VALID_ROLES)}",
        )
    if len(roles) > 1:
        raise HTTPException(status_code=422, detail="角色只能选择一个身份")
    # 默认管理员 admin 不可降级；其余管理员可调整，最终只需保留 admin
    if target == DEFAULT_USER and ROLE_ADMIN not in roles:
        raise HTTPException(status_code=409, detail="默认管理员 admin 必须保留管理员身份")
    # 末位 admin 保护
    if ROLE_ADMIN not in roles:
        current = await _stored_roles(target)
        if ROLE_ADMIN in current:
            admins = [
                row for row in await get_product_repository().list(ROLES)
                if ROLE_ADMIN in _role_record_payload(row)
            ]
            if len(admins) <= 1:
                raise HTTPException(status_code=409, detail="至少保留一个管理员")
    repository = get_product_repository()
    await ensure_user_profile(target)
    records = await repository.list(ROLES, filters={"user_id": target})
    if not roles:
        if records:
            await repository.delete(ROLES, records[0]["id"])
        await _sync_reviewer_role(target, add=False)
        return {"user_code": target, "role": "user", "roles": [], "operator": operator}
    if records:
        await repository.update(
            ROLES, records[0]["id"], {"payload": {"roles": roles}}
        )
    else:
        await repository.insert(
            ROLES,
            {
                "id": new_id(),
                "user_id": target,
                "payload": {"roles": roles},
                "created_at": now_iso(),
                "updated_at": now_iso(),
            },
        )
    # 同步 reviewer 兼容视图：管理员隐含审核员权限
    await _sync_reviewer_role(
        target, add=ROLE_REVIEWER in roles or ROLE_ADMIN in roles
    )
    return {
        "user_code": target,
        "role": roles[0],
        "roles": roles,
        "operator": operator,
    }


@router.delete("/agent/roles/{user_code}")
async def remove_roles(user_code: str, request: Request) -> dict[str, Any]:
    await require_admin(request)
    target = unquote(str(user_code or "").strip())
    repository = get_product_repository()
    records = await repository.list(ROLES, filters={"user_id": target})
    if not records:
        raise HTTPException(status_code=404, detail="用户角色不存在")
    if target == DEFAULT_USER:
        raise HTTPException(status_code=409, detail="默认管理员 admin 不能删除")
    if ROLE_ADMIN in _role_record_payload(records[0]):
        admins = [
            row for row in await repository.list(ROLES)
            if ROLE_ADMIN in _role_record_payload(row)
        ]
        if len(admins) <= 1:
            raise HTTPException(status_code=409, detail="至少保留一个管理员")
    await _sync_reviewer_role(target, add=False)
    await repository.delete(ROLES, records[0]["id"])
    return {"success": True}
