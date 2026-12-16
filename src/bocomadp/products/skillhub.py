"""平台侧技能工作台路由。

上传、列表、详情、删除与装配都面向当前用户的私有技能空间；上架公共
技能库需审批人角色。SkillHub 列表/详情读取仍由 SDK 承接，下载安装
统一落当前用户私有空间。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from ..config import SdkAdapterSettings
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.skill_service import (
    SkillConflictError,
    SkillForbiddenError,
    SkillNotFoundError,
    SkillService,
    SkillServiceError,
)
from .identity import current_user

router = APIRouter(prefix="/api", tags=["platform-skillhub"])


def _skill_service() -> SkillService:
    return SkillService(ManageClient(SdkAdapterSettings.from_env()))


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, SkillNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, SkillConflictError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, SkillForbiddenError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, SkillServiceError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, ManageClientError):
        status = 409 if exc.status_code == 409 else 502
        return HTTPException(status_code=status, detail=exc.detail)
    raise exc


@router.post("/workspace/skill/ensure")
async def ensure_skill(
    payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    """把一批技能装配到当前用户的智能体（公共走 profile，私有走平台绑定）。"""
    agent_code = str(payload.get("agent_code") or "").strip()
    raw_codes = payload.get("skill_codes") or []
    if isinstance(raw_codes, str):
        raw_codes = [raw_codes]
    skill_codes = [str(code).strip() for code in raw_codes if str(code).strip()]
    if not agent_code:
        raise HTTPException(status_code=400, detail="missing agent_code")
    if not skill_codes:
        raise HTTPException(status_code=400, detail="missing skill_codes")
    try:
        await _skill_service().bind_many_for_user(
            agent_code, skill_codes, user_id=current_user(request)
        )
    except (ManageClientError, SkillServiceError) as exc:
        raise _http_error(exc) from exc
    return {"agent_code": agent_code, "skill_codes": skill_codes, "ready": True}


@router.get("/workspace/skill")
async def list_my_skills(
    request: Request, keyword: str = ""
) -> dict[str, Any]:
    """列出当前用户的私有技能。"""
    try:
        return await _skill_service().list_my_skills(
            current_user(request), keyword or None
        )
    except (ManageClientError, SkillServiceError) as exc:
        raise _http_error(exc) from exc


@router.get("/workspace/skill/{skill_code}")
async def get_my_skill(skill_code: str, request: Request) -> dict[str, Any]:
    """读取当前用户私有技能详情（含 SKILL.md 与配套文件）。"""
    try:
        return await _skill_service().get_my_skill(
            current_user(request), skill_code, detail=True
        )
    except (ManageClientError, SkillServiceError) as exc:
        raise _http_error(exc) from exc


@router.delete("/workspace/skill/{skill_code}", status_code=204)
async def delete_my_skill(skill_code: str, request: Request) -> None:
    """删除当前用户私有技能及其绑定。"""
    try:
        await _skill_service().delete_private_skill(
            current_user(request), skill_code
        )
    except (ManageClientError, SkillServiceError) as exc:
        raise _http_error(exc) from exc


@router.post("/workspace/skill/upload", status_code=201)
async def upload_skill(
    request: Request,
    file: UploadFile = File(...),
    skill_code: str = Form(""),
    skill_name: str = Form(""),
    description: str = Form(""),
    user_code: str = Form("admin"),
) -> dict[str, Any]:
    """接收 SKILL.md 或技能归档，保存到当前用户私有技能空间。"""
    raw = await file.read()
    operator = current_user(
        request, fallback=(user_code or "").strip() or "admin"
    )
    try:
        skill = await _skill_service().create_private_from_upload(
            operator,
            file.filename or "",
            raw,
            skill_code=skill_code,
            skill_name=skill_name,
            description=description,
        )
    except (ManageClientError, SkillServiceError) as exc:
        raise _http_error(exc) from exc
    return {
        "skill_code": skill["skill_code"],
        "skill_name": skill["skill_name"],
        "description": skill["description"],
        "source": skill["source"],
    }
