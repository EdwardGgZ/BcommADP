"""平台侧操作日志与 Workspace 文件门面。

Workspace 默认代理 SDK 原生 ``/api/sessions/{id}/outputs``；切到
``platform`` 后端时回落到本地 ``runtime/workspace`` 文件目录。
操作日志是 SDK 缺失能力，借鉴原平台由平台侧自建存储。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from ..capabilities import get_backend
from ..config import SdkAdapterSettings
from ..sdk.manage_client import ManageClient, ManageClientError
from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api", tags=["platform-operations"])
LOG = "operation_logs"
WORKSPACE_ROOT = Path("./runtime/workspace")


def _client() -> ManageClient:
    return ManageClient(SdkAdapterSettings.from_env())


def record_log(action: str, *, agent_id: str = "", **fields: Any) -> None:
    """同步记录操作日志（fire-and-forget，失败不影响主流程）。"""
    try:
        import asyncio

        asyncio.create_task(
            get_product_repository().insert(
                LOG,
                {
                    "id": new_id(),
                    "user_id": "admin",
                    "agent_id": agent_id,
                    "action": action,
                    "created_at": now_iso(),
                    "updated_at": now_iso(),
                    **fields,
                },
            )
        )
    except Exception:
        pass


@router.get("/agents/{agent_id}/tools")
async def agent_tools(agent_id: str) -> dict[str, Any]:
    """兼容原平台 agent 工具列表；绑定关系从 SDK profile 读取。"""
    try:
        profile = await _client().get_profile(agent_id)
    except ManageClientError as exc:
        raise HTTPException(status_code=502, detail=exc.detail) from exc
    items: list[dict[str, Any]] = []
    for tool in profile.get("tools") or []:
        if isinstance(tool, str):
            items.append({"tool_code": tool, "name": tool, "displayName": tool})
        elif isinstance(tool, dict):
            code = tool.get("toolCode") or tool.get("tool_code") or ""
            items.append({
                "tool_code": code,
                "name": code,
                "displayName": tool.get("toolName") or code,
                "toolFilter": tool.get("toolFilter"),
            })
    return {"items": items, "total": len(items)}


@router.get("/agent/operation-logs")
async def list_operation_logs(
    limit: int = 20, offset: int = 0, agent_id: str | None = None
) -> dict[str, Any]:
    filters = {"agent_id": agent_id} if agent_id else None
    items = await get_product_repository().list(LOG, filters=filters)
    return {"items": items[offset:offset + limit], "total": len(items)}


# ── Workspace 文件（AI 产物）───────────────────────────────────

@router.get("/workspace/files")
async def list_workspace_files(agent_id: str = "", session_id: str = "") -> dict[str, Any]:
    if get_backend("workspace") == "sdk":
        if not session_id:
            return {"items": [], "total": 0}
        try:
            result = await _client().list_session_outputs(session_id)
        except ManageClientError as exc:
            raise HTTPException(status_code=502, detail=exc.detail) from exc
        if isinstance(result, list):
            return {"items": result, "total": len(result)}
        return {
            "items": result.get("items") or result.get("outputs") or [],
            "total": result.get("total", len(result.get("items") or result.get("outputs") or [])),
        }
    directory = WORKSPACE_ROOT / agent_id / session_id
    if not directory.exists():
        return {"items": [], "total": 0}
    files = [
        {"name": p.name, "size": p.stat().st_size}
        for p in sorted(directory.glob("*")) if p.is_file()
    ]
    return {"items": files, "total": len(files)}


@router.get("/workspace/files/download")
async def download_workspace_file(
    agent_id: str = "", session_id: str = "", path: str = ""
) -> Any:
    if get_backend("workspace") == "sdk":
        if not session_id or not path:
            raise HTTPException(status_code=400, detail="missing session_id or path")
        # SDK 输出下载走 JSON 响应，直接透传其字段，避免误当文件流处理
        try:
            return await _client().download_session_output(session_id, path)
        except ManageClientError as exc:
            raise HTTPException(status_code=502, detail=exc.detail) from exc
    safe = Path(path).name
    target = WORKSPACE_ROOT / agent_id / session_id / safe
    if not target.exists():
        raise HTTPException(status_code=404, detail="file not found")
    return FileResponse(target, filename=safe)


@router.get("/files/upload/download")
async def download_uploaded_file(
    agent_id: str = "", session_id: str = "", filename: str = ""
) -> FileResponse:
    from .knowledge import BLOB_ROOT

    target = BLOB_ROOT / session_id / Path(filename).name
    if not target.exists():
        raise HTTPException(status_code=404, detail="file not found")
    return FileResponse(target, filename=filename)


@router.get("/files/limits")
async def file_limits() -> dict[str, Any]:
    return {
        "maxSize": 100 * 1024 * 1024,
        "allowedTypes": [".txt", ".md", ".pdf", ".docx", ".png", ".jpg"],
    }
