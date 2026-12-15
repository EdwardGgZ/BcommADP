"""平台侧 SkillHub 补充能力（SDK 有 list/content/download，缺令牌/标签/收藏）。

已有的列表/详情/下载走 SDK `/api/skill/jiaoxin/*`；本模块只补 SDK 没有的
aes-token、标签、收藏/星标、ensure 与技能上传。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api", tags=["platform-skillhub"])
FAVORITES = "hub_favorites"
UPLOADS = "uploads"


@router.get("/workspace/skillhub/aes-token")
async def get_aes_token(userCode: str = "admin") -> dict[str, Any]:
    """AES token 由上游技能市场签发；本地部署返回占位，不伪造凭证。"""
    return {"token": "", "userCode": userCode, "available": False}


@router.get("/workspace/skills/labels")
async def list_skill_labels() -> dict[str, Any]:
    """SDK SkillHub 无标签管理端点；从已落地技能聚合标签。"""
    records = await get_product_repository().list("skills")
    labels: set[str] = set()
    for record in records:
        labels.update((record.get("payload") or {}).get("labels") or [])
    return {
        "items": [
            {"slug": label, "name": label, "displayName": label}
            for label in sorted(labels)
        ]
    }


@router.put("/workspace/skill/star/{skill_id}")
async def star_skill(skill_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    repo = get_product_repository()
    user_id = str(payload.get("user_id") or "admin")
    records = await repo.list(FAVORITES, filters={"user_id": user_id})
    for record in records:
        favorites = set((record.get("payload") or {}).get("skills") or [])
        favorites.add(skill_id)
        await repo.update(FAVORITES, record["id"], {"payload": {"skills": sorted(favorites)}})
        return {"skill_id": skill_id, "starred": True}
    await repo.insert(FAVORITES, {
        "id": new_id(),
        "user_id": user_id,
        "payload": {"skills": [skill_id]},
        "created_at": now_iso(),
        "updated_at": now_iso(),
    })
    return {"skill_id": skill_id, "starred": True}


@router.delete("/workspace/skill/star/{skill_id}", status_code=204)
async def unstar_skill(skill_id: str, user_id: str = "admin") -> None:
    repo = get_product_repository()
    for record in await repo.list(FAVORITES, filters={"user_id": user_id}):
        favorites = set((record.get("payload") or {}).get("skills") or [])
        favorites.discard(skill_id)
        await repo.update(FAVORITES, record["id"], {"payload": {"skills": sorted(favorites)}})


@router.get("/workspace/skills/starred")
async def list_starred_skills(user_id: str = "admin") -> dict[str, Any]:
    records = await get_product_repository().list(FAVORITES, filters={"user_id": user_id})
    skills: list[str] = []
    for record in records:
        skills.extend((record.get("payload") or {}).get("skills") or [])
    return {"items": skills, "total": len(skills)}


@router.post("/workspace/skill/ensure")
async def ensure_skill(payload: dict[str, Any]) -> dict[str, Any]:
    """把一批技能装配到指定 agent：读一次 profile、一次写回。

    请求体：``{"agent_code": "...", "skill_codes": ["..."]}``；技能装配沿用
    SDK manage 的 profile 全量覆盖语义，写后由 SDK 热更新。
    """
    from ..sdk.manage_client import ManageClient, ManageClientError
    from ..config import SdkAdapterSettings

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
        client = ManageClient(SdkAdapterSettings.from_env())
        await client.bind_skills_via_profile(agent_code, skill_codes)
    except ManageClientError as exc:
        raise HTTPException(status_code=502, detail=exc.detail) from exc
    return {"agent_code": agent_code, "skill_codes": skill_codes, "ready": True}


@router.post("/workspace/skill/upload", status_code=201)
async def upload_skill(
    agent_code: str = Form(...),
    session_id: str = Form(""),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """技能包上传：落盘并登记为平台技能，供 SDK 装配时读取。"""
    from pathlib import Path

    blob_root = Path("./runtime/blobs/skills") / (session_id or "global")
    blob_root.mkdir(parents=True, exist_ok=True)
    target = blob_root / (file.filename or "skill.zip")
    content = await file.read()
    target.write_bytes(content)
    record = {
        "id": new_id(),
        "user_id": "admin",
        "name": file.filename or "skill",
        "payload": {
            "filename": file.filename,
            "path": str(target),
            "size": len(content),
            "agent_code": agent_code,
        },
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(UPLOADS, record)
    return {"skill_id": record["id"], "filename": file.filename}
