"""平台侧知识库管理（SDK 无此能力，借鉴原平台 _knowledge_base.py 改造）。

两份 SDK 均没有 knowledge/RAG/向量检索模块和路由，因此该能力固定走
平台实现（能力开关 knowledge=platform）。CRUD + 文档上传 + 状态轮询已实现；
向量索引/搜索先返回空，保留 collection_name 字段，接入真向量库不改表。

知识库及文档按 owner 隔离：普通用户只能管理自己的知识库，审批人
（reviewer 角色）可查看与管理全量。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import httpx
from fastapi import File, Form, HTTPException, Request, UploadFile

from ..services.search_service import SearchService
from .enterprise_tools.config.knowledge_space_config import (
    get_knowledge_space_config,
)
from .identity import current_user, platform_router
from .ownership import (
    OwnershipError,
    require_record,
    visible_owner,
)
from .store import get_product_repository, new_id, now_iso

router = platform_router(prefix="/api/knowledge_bases", tags=["platform-knowledge"])
logger = logging.getLogger("bocomadp.knowledge")

KB = "knowledge_bases"
DOC = "knowledge_documents"
BLOB_ROOT = Path("./runtime/blobs")


def _ownership_http_error(exc: OwnershipError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


async def _require_kb(
    kb_id: str, request: Request
) -> tuple[str, dict[str, Any]]:
    operator = current_user(request)
    repository = get_product_repository()
    try:
        record = await require_record(
            repository, KB, kb_id, operator, resource="知识库", code=kb_id
        )
    except OwnershipError as exc:
        raise _ownership_http_error(exc) from exc
    return operator, record


@router.get("/embedding_models")
async def embedding_models() -> dict[str, Any]:
    return {
        "providers": [],
        "policy": {"kind": "any", "dimension": None},
    }


@router.get("/middleware/parameters_schema")
async def middleware_schema() -> dict[str, Any]:
    return {"parameter_schema": {"type": "object", "properties": {}}}


@router.get("/supported_content_types")
async def supported_types() -> dict[str, Any]:
    return {
        "media_types": ["text/plain", "text/markdown", "application/pdf"],
        "extensions": [".txt", ".md", ".pdf", ".docx"],
    }


def _gateway_headers(request: Request, user_code: str) -> dict[str, str]:
    headers = {
        "Accept": "*/*",
        "userCode": user_code,
        "Jumpcloud-Env": "BASE",
    }
    state = getattr(request, "state", None)
    token = str(getattr(state, "guwp_token", "") or "")
    if not token:
        token = str(
            request.headers.get("guwp-token")
            or request.headers.get("guwptoken")
            or ""
        )
    if token:
        headers["guwpToken"] = token
    return headers


def _gateway_success(payload: Any, service_name: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail=f"{service_name}返回格式异常")
    head = payload.get("RSP_HEAD")
    if isinstance(head, dict) and head:
        if str(head.get("TRAN_SUCCESS") or "") != "1":
            detail = str(
                head.get("TRAN_MSG")
                or payload.get("RSP_BODY", {}).get("error")
                or f"{service_name}处理失败"
            )
            raise HTTPException(status_code=502, detail=detail)
    body = payload.get("RSP_BODY")
    result = body.get("result") if isinstance(body, dict) else None
    if not isinstance(result, dict):
        raise HTTPException(status_code=502, detail=f"{service_name}返回格式异常")
    return result


async def _gateway_post(
    url: str,
    message: dict[str, Any],
    *,
    timeout: float,
    headers: dict[str, str],
    service_name: str,
) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                url,
                headers=headers,
                files={
                    "REQ_MESSAGE": (
                        None,
                        json.dumps(message, ensure_ascii=False),
                    )
                },
            )
            response.raise_for_status()
            payload = response.json()
    except httpx.HTTPError as exc:
        logger.warning(
            "知识空间目录调用失败 url=%s: %s: %s",
            url,
            type(exc).__name__,
            exc,
        )
        raise HTTPException(
            status_code=502, detail=f"{service_name}不可用，请稍后重试"
        ) from exc
    except ValueError as exc:
        logger.warning("知识空间目录响应非 JSON url=%s: %s", url, exc)
        raise HTTPException(
            status_code=502, detail=f"{service_name}返回格式异常"
        ) from exc
    return _gateway_success(payload, service_name)


def _space_view(info: dict[str, Any], category: int | None) -> dict[str, Any]:
    space_id = str(info.get("spaceId") or info.get("id") or "").strip()
    raw_category = info.get("spaceCategory")
    try:
        category_value = int(raw_category) if raw_category is not None else int(category or 0)
    except (TypeError, ValueError):
        category_value = 0
    return {
        "spaceId": space_id,
        "spaceName": str(info.get("spaceName") or info.get("name") or space_id),
        "spaceDes": str(info.get("spaceDes") or info.get("description") or ""),
        "spaceCategory": category_value,
        "belongOrgName": str(info.get("belongOrgName") or ""),
        "createTime": info.get("createTime"),
        "updateTime": info.get("updateTime"),
    }


@router.get("/spaces")
async def list_knowledge_spaces(
    request: Request,
    category: int | None = None,
    page: int = 1,
    size: int = 20,
) -> dict[str, Any]:
    """代理原平台知识空间目录接口（queryPageKnSpace.do）。"""
    user_code = current_user(request)
    config = get_knowledge_space_config()
    if not config.api_url:
        raise HTTPException(status_code=503, detail="知识空间目录服务未配置")
    param: dict[str, Any] = {
        "userCode": user_code,
        "pageNum": max(page, 1),
        "pageSize": max(size, 1),
        "offSet": 0,
    }
    if category is not None:
        param["spaceCategory"] = category
    message = {
        "REQ_HEAD": {"TRAN_PROCESS": "", "TRAN_ID": ""},
        "REQ_BODY": {"param": param},
    }
    result = await _gateway_post(
        config.api_url,
        message,
        timeout=config.timeout,
        headers=_gateway_headers(request, user_code),
        service_name="知识空间目录服务",
    )
    raw_items = result.get("data") if isinstance(result.get("data"), list) else []
    items: list[dict[str, Any]] = []
    for entry in raw_items:
        info = entry.get("spaceInfo") if isinstance(entry, dict) else None
        if not isinstance(info, dict):
            continue
        view = _space_view(info, category)
        if view["spaceId"]:
            items.append(view)
    try:
        total = int(result.get("total") or len(items))
    except (TypeError, ValueError):
        total = len(items)
    return {"items": items, "total": total}


@router.get("/personal-categories")
async def list_personal_categories(
    request: Request,
    page: int = 1,
    size: int = 20,
) -> dict[str, Any]:
    """代理原平台个人知识分类目录接口（queryCategorysByPage.do）。"""
    user_code = current_user(request)
    config = get_knowledge_space_config()
    if not config.personal_category_api_url:
        raise HTTPException(status_code=503, detail="个人知识分类目录服务未配置")
    message = {
        "REQ_HEAD": {"TRAN_PROCESS": "", "TRAN_ID": ""},
        "REQ_BODY": {
            "param": {
                "userCode": user_code,
                "pageNum": max(page, 1),
                "pageSize": max(size, 1),
                "sourceSystem": "1010",
                "categoryType": 1,
            }
        },
    }
    result = await _gateway_post(
        config.personal_category_api_url,
        message,
        timeout=config.timeout,
        headers=_gateway_headers(request, user_code),
        service_name="个人知识分类目录服务",
    )
    raw_items = result.get("infos") if isinstance(result.get("infos"), list) else []
    items: list[dict[str, Any]] = []
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        item_id = str(entry.get("id") or entry.get("spaceId") or "").strip()
        if not item_id:
            continue
        items.append(
            {
                "spaceId": item_id,
                "spaceName": str(entry.get("name") or item_id),
                "spaceDes": str(entry.get("description") or ""),
                "spaceCategory": 1,
                "belongOrgName": "",
                "createTime": entry.get("createTime"),
                "updateTime": entry.get("updateTime"),
            }
        )
    try:
        total = int(result.get("total") or len(items))
    except (TypeError, ValueError):
        total = len(items)
    return {"items": items, "total": total}


@router.post("/", status_code=201)
async def create_kb(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="missing name")
    operator = current_user(request)
    kb_id = new_id()
    record = {
        "id": kb_id,
        "user_id": operator,
        "name": name,
        "description": payload.get("description", ""),
        "embedding_model_config": payload.get("embedding_model_config") or {},
        "collection_name": f"kb_{kb_id}",
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(KB, record)
    return {"knowledge_base_id": kb_id}


@router.get("/")
async def list_kbs(request: Request) -> dict[str, Any]:
    owner = await visible_owner(current_user(request))
    filters = None if owner is None else {"user_id": owner}
    records = await get_product_repository().list(KB, filters=filters)
    return {"items": records, "total": len(records)}


@router.get("/{kb_id}")
async def get_kb(kb_id: str, request: Request) -> dict[str, Any]:
    _, record = await _require_kb(kb_id, request)
    return {**record, "editable": True}


@router.patch("/{kb_id}")
async def update_kb(
    kb_id: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    _, record = await _require_kb(kb_id, request)
    changes = {k: payload[k] for k in ("name", "description") if k in payload}
    updated = await get_product_repository().update(KB, kb_id, changes)
    return {**(updated or record), "editable": True}


@router.delete("/{kb_id}", status_code=204)
async def delete_kb(kb_id: str, request: Request) -> None:
    await _require_kb(kb_id, request)
    docs = await get_product_repository().list(DOC, filters={"knowledge_base_id": kb_id})
    for doc in docs:
        await get_product_repository().delete(DOC, doc["id"])
    if not await get_product_repository().delete(KB, kb_id):
        raise HTTPException(status_code=404, detail="knowledge base not found")


@router.get("/{kb_id}/documents")
async def list_documents(kb_id: str, request: Request) -> dict[str, Any]:
    await _require_kb(kb_id, request)
    docs = await get_product_repository().list(DOC, filters={"knowledge_base_id": kb_id})
    return {"documents": docs, "total": len(docs)}


@router.get("/{kb_id}/documents/status")
async def document_status(
    kb_id: str, request: Request, ids: str = ""
) -> dict[str, Any]:
    await _require_kb(kb_id, request)
    wanted = {item for item in ids.split(",") if item}
    docs = await get_product_repository().list(DOC, filters={"knowledge_base_id": kb_id})
    return {"items": [d for d in docs if d["id"] in wanted]}


@router.post("/{kb_id}/documents", status_code=201)
async def upload_document(
    kb_id: str,
    request: Request,
    file: UploadFile = File(...),
    content_type: str | None = Form(None),
) -> dict[str, Any]:
    operator, kb = await _require_kb(kb_id, request)
    doc_id = new_id()
    blob_dir = BLOB_ROOT / kb_id
    blob_dir.mkdir(parents=True, exist_ok=True)
    content = await file.read()
    (blob_dir / doc_id).write_bytes(content)
    record = {
        "id": doc_id,
        "user_id": kb.get("user_id") or operator,
        "knowledge_base_id": kb_id,
        "status": "pending",
        "filename": file.filename or "unnamed",
        "size": len(content),
        "content_type": content_type or file.content_type,
        "blob_uri": f"local://kb/{kb_id}/{doc_id}",
        "error": None,
        "chunk_count": 0,
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    await get_product_repository().insert(DOC, record)
    return {
        "document_id": doc_id,
        "filename": record["filename"],
        "status": "pending",
    }


@router.delete("/{kb_id}/documents/{document_id}", status_code=204)
async def delete_document(
    kb_id: str, document_id: str, request: Request
) -> None:
    await _require_kb(kb_id, request)
    doc = await get_product_repository().get(DOC, document_id)
    if doc is None or doc.get("knowledge_base_id") != kb_id:
        raise HTTPException(status_code=404, detail="document not found")
    await get_product_repository().delete(DOC, document_id)
    blob = BLOB_ROOT / kb_id / document_id
    if blob.exists():
        blob.unlink()


@router.post("/{kb_id}/search")
async def search_kb(
    kb_id: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    """统一走 ``SearchService`` 知识库检索，返回命中片段与来源。"""
    await _require_kb(kb_id, request)
    query = str(payload.get("query") or payload.get("question") or "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="missing query")
    return await SearchService().search_knowledge(
        query, user_code=current_user(request)
    )
