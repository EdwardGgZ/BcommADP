"""平台侧知识库管理（SDK 无此能力，借鉴原平台 _knowledge_base.py 改造）。

两份 SDK 均没有 knowledge/RAG/向量检索模块和路由，因此该能力固定走
平台实现（能力开关 knowledge=platform）。CRUD + 文档上传 + 状态轮询已实现；
向量索引/搜索先返回空，保留 collection_name 字段，接入真向量库不改表。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from .store import get_product_repository, new_id, now_iso

router = APIRouter(prefix="/api/knowledge_bases", tags=["platform-knowledge"])

KB = "knowledge_bases"
DOC = "knowledge_documents"
BLOB_ROOT = Path("./runtime/blobs")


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
async def create_kb(payload: dict[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="missing name")
    kb_id = new_id()
    record = {
        "id": kb_id,
        "user_id": str(payload.get("user_id") or "admin"),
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
async def list_kbs() -> dict[str, Any]:
    records = await get_product_repository().list(KB)
    return {"items": records, "total": len(records)}


@router.get("/{kb_id}")
async def get_kb(kb_id: str) -> dict[str, Any]:
    record = await get_product_repository().get(KB, kb_id)
    if record is None:
        raise HTTPException(status_code=404, detail="knowledge base not found")
    return {**record, "editable": True}


@router.patch("/{kb_id}")
async def update_kb(kb_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    record = await get_product_repository().get(KB, kb_id)
    if record is None:
        raise HTTPException(status_code=404, detail="knowledge base not found")
    changes = {k: payload[k] for k in ("name", "description") if k in payload}
    updated = await get_product_repository().update(KB, kb_id, changes)
    return {**(updated or record), "editable": True}


@router.delete("/{kb_id}", status_code=204)
async def delete_kb(kb_id: str) -> None:
    docs = await get_product_repository().list(DOC, filters={"knowledge_base_id": kb_id})
    for doc in docs:
        await get_product_repository().delete(DOC, doc["id"])
    if not await get_product_repository().delete(KB, kb_id):
        raise HTTPException(status_code=404, detail="knowledge base not found")


@router.get("/{kb_id}/documents")
async def list_documents(kb_id: str) -> dict[str, Any]:
    docs = await get_product_repository().list(DOC, filters={"knowledge_base_id": kb_id})
    return {"documents": docs, "total": len(docs)}


@router.get("/{kb_id}/documents/status")
async def document_status(kb_id: str, ids: str = "") -> dict[str, Any]:
    wanted = {item for item in ids.split(",") if item}
    docs = await get_product_repository().list(DOC, filters={"knowledge_base_id": kb_id})
    return {"items": [d for d in docs if d["id"] in wanted]}


@router.post("/{kb_id}/documents", status_code=201)
async def upload_document(
    kb_id: str,
    file: UploadFile = File(...),
    content_type: str | None = Form(None),
) -> dict[str, Any]:
    kb = await get_product_repository().get(KB, kb_id)
    if kb is None:
        raise HTTPException(status_code=404, detail="knowledge base not found")
    doc_id = new_id()
    blob_dir = BLOB_ROOT / kb_id
    blob_dir.mkdir(parents=True, exist_ok=True)
    content = await file.read()
    (blob_dir / doc_id).write_bytes(content)
    record = {
        "id": doc_id,
        "user_id": kb.get("user_id", "admin"),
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
async def delete_document(kb_id: str, document_id: str) -> None:
    if not await get_product_repository().delete(DOC, document_id):
        raise HTTPException(status_code=404, detail="document not found")
    blob = BLOB_ROOT / kb_id / document_id
    if blob.exists():
        blob.unlink()


@router.post("/{kb_id}/search")
async def search_kb(kb_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """走 SDK 配置的 FAQ 知识服务（mock/真实由 FAQ_API_BASE_URL 决定）。"""
    import httpx

    from bocomagent.common.config import settings as sdk_settings

    faq_url = sdk_settings.FAQ_API_BASE_URL
    if not faq_url:
        return {"results": [], "total": 0}
    query = str(payload.get("query") or payload.get("question") or "")
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                faq_url,
                data={"keyword": query},
            )
            if response.is_error:
                return {"results": [], "total": 0}
            data = response.json()
    except Exception:
        return {"results": [], "total": 0}
    result = data.get("result") or data
    groups = (result.get("rerankResultList") or []) or (result.get("textGroupList") or [])
    items = [
        {
            "content": item.get("content") or item.get("text") or "",
            "score": item.get("score", 0),
            "source": item.get("source") or kb_id,
        }
        for item in groups
        if isinstance(item, dict)
    ]
    return {"results": items, "total": len(items)}
