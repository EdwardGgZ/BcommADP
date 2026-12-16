"""平台侧知识库管理（SDK 无此能力，借鉴原平台 _knowledge_base.py 改造）。

两份 SDK 均没有 knowledge/RAG/向量检索模块和路由，因此该能力固定走
平台实现（能力开关 knowledge=platform）。CRUD + 文档上传 + 状态轮询已实现；
向量索引/搜索先返回空，保留 collection_name 字段，接入真向量库不改表。

知识库及文档按 owner 隔离：普通用户只能管理自己的知识库，审批人
（reviewer 角色）可查看与管理全量。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from ..services.search_service import SearchService
from .identity import current_user
from .ownership import (
    OwnershipError,
    require_record,
    visible_owner,
)
from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api/knowledge_bases", tags=["platform-knowledge"])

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
        query, user_code=current_user(request, fallback="")
    )
