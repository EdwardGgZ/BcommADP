"""平台侧 SkillHub 补充能力。

SkillHub 的列表/详情/下载与 skill_config 均由 SDK 承接；本模块只做两件平台侧的事：
把一批已安装技能装配到 Agent，以及接收用户上传的技能包后转成 SDK skill_config。
平台不保存技能正文副本，技能真源始终是 SDK manage 的 skills 资源。
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from ..config import SdkAdapterSettings
from ..sdk.manage_client import ManageClient, ManageClientError

router = APIRouter(prefix="/api", tags=["platform-skillhub"])

SKILL_CODE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,99}$")


def _frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    meta: dict[str, str] = {}
    for line in text[3:end].splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip().strip("\"'")
        if key and value:
            meta[key] = value
    return meta


def _strip_frontmatter(text: str) -> str:
    if not text.startswith("---"):
        return text
    end = text.find("\n---", 3)
    if end < 0:
        return text
    return text[end + 4:].lstrip("\r\n")


def _extract_skill_md(filename: str, raw: bytes) -> tuple[str, str]:
    name = filename.lower()
    if name.endswith(".zip"):
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                candidates = [
                    item for item in archive.namelist()
                    if Path(item).name == "SKILL.md" and not item.endswith("/")
                ]
                if not candidates:
                    raise HTTPException(status_code=400, detail="技能包中缺少 SKILL.md")
                target = sorted(candidates, key=lambda item: (item.count("/"), len(item)))[0]
                markdown = archive.read(target).decode("utf-8")
                folder = Path(target).parent.name if "/" in target else ""
                return markdown, folder
        except (zipfile.BadZipFile, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail="技能包格式无效") from exc
    try:
        return raw.decode("utf-8"), ""
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="技能文件必须为 UTF-8 文本或 zip 包") from exc


@router.post("/workspace/skill/ensure")
async def ensure_skill(payload: dict[str, Any]) -> dict[str, Any]:
    """把一批已安装技能装配到指定 agent：读一次 profile、一次写回。

    请求体：``{"agent_code": "...", "skill_codes": ["..."]}``；技能装配沿用
    SDK manage 的 profile 全量覆盖语义，写后由 SDK 热更新。
    """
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
    file: UploadFile = File(...),
    skill_code: str = Form(""),
    skill_name: str = Form(""),
    description: str = Form(""),
    user_code: str = Form("admin"),
) -> dict[str, Any]:
    """接收 SKILL.md 或技能 zip，转成 SDK skill_config。

    SKILL.md frontmatter 的 ``name``/``description`` 可作为缺省；上传入口只负责
    解析与校验，正文写入 SDK manage 的 ``skills`` 资源，绑定仍走 profile。
    """
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="技能文件为空")
    markdown, folder = _extract_skill_md(file.filename or "", raw)
    meta = _frontmatter(markdown)
    code = (skill_code or meta.get("name") or folder or Path(file.filename or "skill").stem).strip()
    if not SKILL_CODE_RE.fullmatch(code):
        raise HTTPException(
            status_code=400,
            detail="skill_code 必须以字母、数字或下划线开头，仅含字母、数字、下划线、短横线，最长 100 位",
        )
    name = (skill_name or meta.get("name") or code).strip()
    desc = (description or meta.get("description") or "").strip()
    try:
        client = ManageClient(SdkAdapterSettings.from_env())
        await client.create_resource(
            "skills",
            {
                "skill_code": code,
                "skill_name": name,
                "description": desc,
                "source": "manual",
                "content": _strip_frontmatter(markdown),
            },
            operator=user_code,
        )
    except ManageClientError as exc:
        status = 409 if exc.status_code == 409 else 502
        raise HTTPException(status_code=status, detail=exc.detail) from exc
    return {
        "skill_code": code,
        "skill_name": name,
        "description": desc,
        "source": "manual",
    }
