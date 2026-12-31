"""平台侧操作日志与 Workspace 文件门面。

Workspace 默认代理 SDK 固定 POST ``/api/sessions/outputs`` 与
``/api/sessions/outputs/download``；切到 ``platform`` 后端时回落到本地
``runtime/workspace`` 文件目录。操作日志是 SDK 缺失能力，借鉴原平台由
平台侧自建存储。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

from fastapi import File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response

from ..adapters.bocomagent import get_runtime_config, get_workspace_files
from ..capabilities import get_backend
from ..config import PlatformSettings, SdkAdapterSettings
from ..sdk.manage_client import (
    ManageClient,
    ManageClientError,
    ManageFileResponse,
)
from ..services.upload_service import UploadService, UploadServiceError, safe_segment
from .identity import current_user, platform_router
from .ownership import (
    OwnershipError,
    owner_filters,
    require_record,
    require_record_access,
    request_scope,
    visible_owner,
)
from .store import get_product_repository, new_id, now_iso

router = platform_router(prefix="/api", tags=["platform-operations"])
LOG = "operation_logs"
WORKSPACE_ROOT = Path("./runtime/workspace")


def _client() -> ManageClient:
    return ManageClient(SdkAdapterSettings.from_env())


def _ownership_http_error(exc: OwnershipError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def record_log(
    action: str,
    *,
    agent_code: str = "",
    user_id: str = "admin",
    **fields: Any,
) -> None:
    """同步记录操作日志（fire-and-forget，失败不影响主流程）。"""
    try:
        import asyncio

        asyncio.create_task(
            get_product_repository().insert(
                LOG,
                {
                    "id": new_id(),
                    "user_id": user_id,
                    "agent_code": agent_code,
                    "action": action,
                    "created_at": now_iso(),
                    "updated_at": now_iso(),
                    **fields,
                },
            )
        )
    except Exception:
        pass


@router.get("/agent/operation-logs")
async def list_operation_logs(
    request: Request,
    limit: int = 20,
    offset: int = 0,
    agent_code: str | None = None,
) -> dict[str, Any]:
    owner = await visible_owner(current_user(request))
    filters = owner_filters(owner, agent_code=agent_code)
    items = await get_product_repository().list(LOG, filters=filters)
    return {"items": items[offset:offset + limit], "total": len(items)}


# ── Workspace 文件（AI 产物）───────────────────────────────────

def _output_items(
    files: list[dict[str, Any]], *, session_id: str, agent_code: str
) -> list[dict[str, Any]]:
    return [
        {
            "name": item["name"],
            "size": int(item.get("size") or 0),
            "downloadUrl": (
                f"/api/workspace/files/download?agent_code={agent_code}"
                f"&session_id={session_id}&path={quote(str(item['name']), safe='')}"
            ),
        }
        for item in files
    ]


def _attachment_response(filename: str, content: bytes) -> Response:
    encoded = quote(filename, safe="")
    return Response(
        content=content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": (
                f"attachment; filename*=UTF-8''{encoded}"
            )
        },
    )


def _manage_file_response(result: ManageFileResponse) -> Response:
    headers = (
        {"Content-Disposition": result.content_disposition}
        if result.content_disposition
        else None
    )
    return Response(
        content=result.content,
        media_type=result.media_type,
        headers=headers,
    )


def _view_locator(result: Any) -> tuple[str, str, str] | None:
    """从 SDK 文件响应/定位串解析三段式 (userId, sessionId, objectName)。"""
    if not isinstance(result, dict):
        return None
    raw = str(
        result.get("viewUrl") or result.get("viewPath") or result.get("downloadUrl") or ""
    ).strip()
    if not raw:
        return None
    if "/view/" in raw:
        raw = raw.split("/view/", 1)[1].split("?", 1)[0]
    parts = raw.split("/", 2)
    if len(parts) != 3 or not all(parts):
        return None
    return tuple(unquote(part) for part in parts)  # type: ignore[return-value]


async def _resolve_sdk_file_result(
    result: Any,
    *,
    identity_headers: dict[str, str] | None = None,
) -> Any:
    """SDK 下载返回二进制时直接交付；返回 viewPath JSON 时再经 POST view 取字节。"""
    if isinstance(result, ManageFileResponse) or not isinstance(result, dict):
        return result
    locator = _view_locator(result)
    if locator is None:
        return result
    try:
        return await _client().view_multimodal_scoped(
            *locator,
            download=True,
            identity_headers=identity_headers,
        )
    except ManageClientError as exc:
        raise HTTPException(status_code=502, detail=exc.detail) from exc


def _sdk_outputs_supported() -> bool:
    """SDK 原生会话产物路由只支持 OpenTrek 系后端。"""
    backend = PlatformSettings.from_env().workspace_backend
    return backend in ("opentrek", "opentrek_http")


async def _sdk_outputs(
    session_id: str,
    agent_code: str = "",
    identity_headers: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    try:
        result = await _client().list_session_outputs(
            session_id,
            agent_code=agent_code,
            identity_headers=identity_headers,
        )
    except ManageClientError as exc:
        if exc.status_code == 400:
            return None
        raise HTTPException(status_code=502, detail=exc.detail) from exc
    raw_items = (
        result
        if isinstance(result, list)
        else (result.get("items") or result.get("outputs") or [])
    )
    items = _output_items(
        [item for item in raw_items if isinstance(item, dict)],
        session_id=session_id,
        agent_code=agent_code,
    )
    total = len(items) if isinstance(result, list) else int(
        result.get("total", len(items))
    )
    return {"items": items, "total": total}


@router.get("/workspace/files")
async def list_workspace_files(
    request: Request, agent_code: str = "", session_id: str = ""
) -> dict[str, Any]:
    if get_backend("workspace") == "sdk":
        if not session_id:
            return {"items": [], "total": 0}
        if _sdk_outputs_supported():
            result = await _sdk_outputs(
                session_id, agent_code, dict(request.headers)
            )
            if result is not None:
                return result
        files = await get_workspace_files().list_outputs(
            user_id=current_user(request),
            agent_code=agent_code,
            session_id=session_id,
            isolation=PlatformSettings.from_env().workspace_isolation,
        )
        items = _output_items(files, session_id=session_id, agent_code=agent_code)
        return {"items": items, "total": len(items)}
    directory = WORKSPACE_ROOT / agent_code / session_id
    if not directory.exists():
        return {"items": [], "total": 0}
    files = [
        {"name": p.name, "size": p.stat().st_size}
        for p in sorted(directory.glob("*")) if p.is_file()
    ]
    return {"items": files, "total": len(files)}


@router.get("/workspace/files/download")
async def download_workspace_file(
    request: Request, agent_code: str = "", session_id: str = "", path: str = ""
) -> Any:
    if not session_id or not path:
        raise HTTPException(status_code=400, detail="missing session_id or path")
    safe = Path(path).name
    if get_backend("workspace") == "sdk":
        if _sdk_outputs_supported():
            headers = dict(request.headers)
            try:
                result = await _client().download_session_output(
                    session_id,
                    path,
                    agent_code=agent_code,
                    identity_headers=headers,
                )
            except ManageClientError as exc:
                if exc.status_code not in (400, 404):
                    raise HTTPException(status_code=502, detail=exc.detail) from exc
            else:
                result = await _resolve_sdk_file_result(
                    result, identity_headers=headers
                )
                if isinstance(result, ManageFileResponse):
                    return _manage_file_response(result)
                return result
        content = await get_workspace_files().read_output(
            user_id=current_user(request),
            agent_code=agent_code,
            session_id=session_id,
            isolation=PlatformSettings.from_env().workspace_isolation,
            filename=safe,
        )
        if content is not None:
            return _attachment_response(safe, content)
        raise HTTPException(status_code=404, detail="file not found")
    target = WORKSPACE_ROOT / agent_code / session_id / safe
    if not target.exists():
        raise HTTPException(status_code=404, detail="file not found")
    return FileResponse(target, filename=safe)


async def _require_upload_file_access(
    *, session_id: str, filename: str, request: Request
) -> dict[str, Any]:
    operator = current_user(request)
    repository = get_product_repository()
    record = None
    for item in await repository.list("uploads"):
        payload = item.get("payload") or {}
        if (
            payload.get("session_id") == session_id
            and payload.get("filename") == filename
        ):
            record = item
            break
    try:
        return await require_record_access(
            record,
            operator,
            resource="上传文件",
            code=(
                str(record.get("id") or "")
                if record is not None
                else f"{session_id}/{filename}"
            ),
        )
    except OwnershipError as exc:
        raise _ownership_http_error(exc) from exc


@router.get("/files/upload/download")
async def download_uploaded_file(
    request: Request,
    agent_code: str = "",
    session_id: str = "",
    filename: str = "",
) -> Any:
    from .knowledge import BLOB_ROOT

    if not session_id or not filename:
        raise HTTPException(status_code=400, detail="missing session_id or filename")
    name = Path(filename).name
    record = await _require_upload_file_access(
        session_id=session_id, filename=name, request=request
    )
    payload = record.get("payload") or {}
    if payload.get("storage") == "oss":
        headers = dict(request.headers)
        view_path = str(payload.get("view_path") or "").strip()
        try:
            if view_path:
                result = await _client().view_multimodal_scoped(
                    *tuple(view_path.split("/", 2)),
                    download=True,
                    identity_headers=headers,
                )
            else:
                file_id = str(payload.get("file_id") or "").strip()
                if not file_id:
                    raise HTTPException(status_code=404, detail="file not found")
                result = await _client().view_multimodal_file(
                    file_id, identity_headers=headers
                )
        except ManageClientError as exc:
            if exc.status_code == 404:
                raise HTTPException(status_code=404, detail="file not found") from exc
            raise HTTPException(status_code=502, detail=exc.detail) from exc
        return _manage_file_response(result)
    target = BLOB_ROOT / safe_segment(session_id) / name
    if not target.exists():
        raise HTTPException(status_code=404, detail="file not found")
    return FileResponse(target, filename=filename)


@router.post("/files/uploads", status_code=201)
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    session_id: str = Form(""),
    agent_code: str = Form(""),
) -> dict[str, Any]:
    """平台受管上传入口：本地 blob/workspace inputs，OSS 配置时转 SDK 原生上传。"""
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="文件为空")
    operator = current_user(request)
    forwarded = {key: value for key, value in request.headers.items()}
    try:
        return await UploadService().upload(
            filename=file.filename or "file",
            content=content,
            content_type=file.content_type or "",
            session_id=session_id.strip(),
            agent_code=agent_code.strip(),
            user_id=operator,
            headers=forwarded,
        )
    except UploadServiceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/files/uploads")
async def list_uploads(
    request: Request, user_id: str | None = None
) -> dict[str, Any]:
    operator, all_access = await request_scope(request)
    if all_access:
        owner = (user_id or "").strip() or None
    else:
        owner = operator
    items = await get_product_repository().list(
        "uploads", filters=owner_filters(owner)
    )
    return {"items": items, "total": len(items)}


@router.delete("/files/upload/{upload_id}", status_code=204)
async def delete_upload(upload_id: str, request: Request) -> None:
    operator = current_user(request)
    repository = get_product_repository()
    try:
        record = await require_record(
            repository,
            "uploads",
            upload_id,
            operator,
            resource="上传文件",
            code=upload_id,
        )
    except OwnershipError as exc:
        raise _ownership_http_error(exc) from exc
    path = Path((record.get("payload") or {}).get("path", ""))
    if path.is_file():
        path.unlink()
    await repository.delete("uploads", upload_id)


@router.get("/files/limits")
async def file_limits() -> dict[str, Any]:
    return {
        "maxSize": 100 * 1024 * 1024,
        "allowedTypes": [".txt", ".md", ".pdf", ".docx", ".png", ".jpg"],
    }
