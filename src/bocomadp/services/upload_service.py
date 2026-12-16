"""平台受管文件上传服务。

统一入口同时承接两种存储路径：
- 配置对象存储（OSS）时经 ``ManageClient`` 调 SDK 原生多模态上传，附件真源为 OSS，
  会话消息用返回的附件地址走 SDK ``fetch_attachment_to_sandbox`` 入箱；
- 未配置对象存储时落到平台本地 blob 存储，并在 workspace 开启时按会话写入
  本地 workspace 的 ``inputs/`` 目录，模型可直接用文件工具读取。
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from urllib.parse import quote
from typing import Any

from ..adapters.bocomagent import get_runtime_config, get_workspace_files
from ..config import PlatformSettings, SdkAdapterSettings
from ..sdk.manage_client import ManageClient, ManageClientError
from ..products.store import get_product_repository, new_id, now_iso

UPLOAD_DOMAIN = "uploads"
BLOB_ROOT = Path("./runtime/blobs")
_FORWARD_HEADERS = (
    "guwp-token",
    "guwptoken",
    "authorization",
    "cookie",
    "x-user-id",
    "usercode",
)


class UploadServiceError(ValueError):
    """上传参数或上游处理异常。"""


def _safe_filename(filename: str) -> str:
    raw = (filename or "").replace("\\", "/").strip()
    name = raw.rsplit("/", 1)[-1]
    if name in ("", ".", ".."):
        raise UploadServiceError("文件名无效")
    return name


def safe_segment(value: str) -> str:
    return re.sub(r"[^\w\-.]", "_", (value or "").strip()) or "default"


def _content_block(filename: str, url: str) -> dict[str, Any]:
    return {
        "type": "file_url",
        "file_url": {"url": url, "name": filename},
    }


class UploadService:
    def __init__(
        self,
        client: ManageClient | None = None,
        *,
        workspace: Any = None,
        repository: Any = None,
    ) -> None:
        self.client = client or ManageClient(SdkAdapterSettings.from_env())
        self._workspace = workspace
        self._repository = repository

    def _repo(self) -> Any:
        return self._repository or get_product_repository()

    async def upload(
        self,
        *,
        filename: str,
        content: bytes,
        content_type: str = "",
        session_id: str = "",
        agent_code: str = "",
        user_id: str = "admin",
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        name = _safe_filename(filename)
        media_type = content_type or "application/octet-stream"
        upload_id = new_id()

        if get_runtime_config().oss_configured():
            forwarded = {
                key: value
                for key, value in (headers or {}).items()
                if key.lower() in _FORWARD_HEADERS
            }
            try:
                result = await self.client.upload_multimodal(
                    filename=name,
                    content=content,
                    content_type=media_type,
                    session_id=session_id,
                    headers=forwarded,
                )
            except ManageClientError as exc:
                raise UploadServiceError(f"SDK 多模态上传失败: {exc.detail}") from exc
            view_path = str(result.get("viewPath") or "")
            url = (
                f"/api/multimodal/view/{view_path}"
                if view_path
                else str(result.get("url") or "")
            )
            filename = str(result.get("filename") or name)
            size = int(result.get("size") or len(content))
            kind = str(result.get("kind") or "document")
            storage = "oss"
            extra: dict[str, Any] = {
                "file_id": str(result.get("fileId") or ""),
                "view_path": view_path or None,
                "kind": kind,
            }
        else:
            segment = safe_segment(session_id)
            directory = BLOB_ROOT / segment
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / name
            target.write_bytes(content)
            url = (
                f"/api/files/upload/download?session_id={quote(session_id, safe='')}"
                f"&filename={quote(name, safe='')}"
            )
            filename = name
            size = len(content)
            storage = "local"
            extra = {"path": str(target)}

            extra["kind"] = "document"

        workspace_port = self._workspace or get_workspace_files()
        if session_id and workspace_port.enabled():
            isolation = PlatformSettings.from_env().workspace_isolation
            try:
                workspace_input = await workspace_port.write_input(
                    user_id=user_id,
                    agent_code=agent_code,
                    session_id=session_id,
                    isolation=isolation,
                    filename=name if storage == "local" else filename,
                    content=content,
                )
            except Exception as exc:  # noqa: BLE001 - 沙箱写入失败提示给调用方
                raise UploadServiceError(f"写入会话工作区失败: {exc}") from exc
            if workspace_input:
                extra["workspace_input"] = workspace_input

        record_id = upload_id
        record = {
            "id": record_id,
            "user_id": user_id,
            "created_at": now_iso(),
            "updated_at": now_iso(),
            "payload": {
                "upload_id": upload_id,
                "filename": filename,
                "size": size,
                "content_type": media_type,
                "session_id": session_id,
                "agent_code": agent_code,
                "url": url,
                "storage": storage,
                **{k: v for k, v in extra.items() if v is not None},
            },
        }
        await self._repo().insert(UPLOAD_DOMAIN, record)
        return {
            "upload_id": upload_id,
            "filename": filename,
            "size": size,
            "content_type": media_type,
            "session_id": session_id,
            "url": url,
        }


def build_message_content(
    text: str, uploads: list[dict[str, Any]]
) -> str | list[dict[str, Any]]:
    """按 SDK 多模态 content 契约组装消息内容；无附件时返回纯文本。"""
    if not uploads:
        return text
    blocks: list[dict[str, Any]] = []
    if text:
        blocks.append({"type": "text", "text": text})
    for item in uploads:
        filename = str(item.get("filename") or "")
        url = str(item.get("url") or "")
        if url:
            blocks.append(_content_block(filename, url))
    return blocks or text
