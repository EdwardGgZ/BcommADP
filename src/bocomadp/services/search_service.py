"""平台统一检索服务。

封装三类检索能力，HTTP 路由与运行期工具共用同一入口：

- FAQ 检索：走 SDK 配置的 ``FAQ_API_BASE_URL`` / ``FAQ_PARAMS``，只召回 FAQ 类型；
- 知识库检索：走 ``KNOWLEDGE_API_BASE_URL`` / ``KNOWLEDGE_PARAMS``，混合召回知识切片；
- 联网检索：走平台配置的 ``ONLINE_SEARCH_API_BASE_URL``，对接外部搜索服务。

知识服务平台请求契约为 ``application/x-www-form-urlencoded`` 单字段
``REQ_MESSAGE`` 承载 ``{"REQ_HEAD": {}, "REQ_BODY": {"param": {...}}}``；
响应外层为 ``RSP_HEAD`` + ``RSP_BODY``。任一路径未配置或调用失败时返回
明确的不可用提示，不向上抛异常。
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from ..adapters.bocomagent import get_runtime_config
from ..config import PlatformSettings

logger = logging.getLogger("bocomadp.search")

_RESULT_GROUPS = ("rerankResultList", "textGroupList", "vectorGroupList")
_MAX_KEYWORD_LENGTH = 1000


def _record_search_failure(channel: str, reason: str) -> None:
    """知识库/FAQ/联网检索失败信号；采集层 fail-open，不影响检索降级返回。

    未配置服务地址属于部署态缺失，不计入失败信号（否则未接入环境会持续告警）。
    """
    try:
        from ..alerting import signals

        signals.emit_counter(
            signals.KIND_KNOWLEDGE_SEARCH_FAILED,
            scope=f"global:{channel}:{reason}",
        )
    except Exception:  # noqa: BLE001 - 预警采集永不影响检索
        logger.debug("search: emit failure signal failed", exc_info=True)


def _result(
    *,
    available: bool,
    message: str = "",
    query: str = "",
    results: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    items = results or []
    return {
        "available": available,
        "message": message,
        "query": query,
        "results": items,
        "total": len(items),
    }


def _unavailable(message: str, query: str = "") -> dict[str, Any]:
    return _result(available=False, message=message, query=query)


def _search_param(
    query: str,
    *,
    user_code: str,
    configured: dict[str, Any],
    force_faq: bool,
) -> dict[str, Any]:
    param: dict[str, Any] = dict(configured)
    param["keyword"] = query[:_MAX_KEYWORD_LENGTH]
    param["searchType"] = str(param.get("searchType") or "0")
    if user_code:
        param["userCode"] = user_code
    elif not param.get("userCode"):
        param["userCode"] = ""
    if force_faq:
        param["qaType"] = [0]
    return param


def _req_form(param: dict[str, Any]) -> dict[str, str]:
    message = {
        "REQ_HEAD": {},
        "REQ_BODY": {"param": param},
    }
    return {"REQ_MESSAGE": json.dumps(message, ensure_ascii=False)}


def _normalize_hit(item: dict[str, Any], *, faq_only: bool) -> dict[str, Any] | None:
    content = str(item.get("content") or "").strip()
    if not content:
        return None
    qa_type = str(item.get("qaType") or "")
    if faq_only and qa_type != "FAQ":
        return None
    file_name = str(item.get("fileName") or "").strip()
    chunk_id = str(item.get("paraId") or "").strip()
    title = str(item.get("paraTitle") or "").strip() or file_name
    try:
        score = float(item.get("score") or 0.0)
    except (TypeError, ValueError):
        score = 0.0
    return {
        "content": content,
        "title": title,
        "score": score,
        "source": file_name or chunk_id,
        "document_id": str(item.get("fileId") or "").strip(),
        "chunk_id": chunk_id,
        "qa_type": qa_type,
    }


def _parse_knowledge_response(
    data: Any, *, query: str, faq_only: bool
) -> dict[str, Any]:
    if not isinstance(data, dict):
        return _unavailable("知识检索服务返回格式异常", query)
    head = data.get("RSP_HEAD")
    if isinstance(head, dict) and head:
        success = str(head.get("TRAN_SUCCESS") or "") in ("1", "true", "True")
        if not success:
            detail = str(head.get("TRAN_MSG") or "知识检索服务处理失败")
            return _unavailable(detail, query)
    container = data.get("RSP_BODY") if isinstance(data.get("RSP_BODY"), dict) else data
    result = container.get("result") if isinstance(container, dict) else None
    if not isinstance(result, dict):
        return _unavailable("知识检索服务返回格式异常", query)

    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for group_name in _RESULT_GROUPS:
        group = result.get(group_name)
        if not isinstance(group, list):
            continue
        for raw in group:
            if not isinstance(raw, dict):
                continue
            hit = _normalize_hit(raw, faq_only=faq_only)
            if hit is None:
                continue
            key = hit["chunk_id"] or hit["content"]
            if key in seen:
                continue
            seen.add(key)
            items.append(hit)
    message = "" if items else "未检索到相关知识"
    return _result(available=True, message=message, query=query, results=items)


class SearchService:
    """FAQ、知识库与联网检索的统一入口。"""

    def __init__(
        self,
        runtime_config: Any = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._runtime_config = runtime_config
        self._transport = transport

    def _config(self) -> Any:
        return self._runtime_config or get_runtime_config()

    async def _post_form(
        self, url: str, param: dict[str, Any], *, timeout: float
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(
            timeout=timeout, transport=self._transport
        ) as client:
            response = await client.post(url, data=_req_form(param))
            response.raise_for_status()
            return response.json()

    async def _search(
        self,
        query: str,
        *,
        user_code: str,
        url: str,
        configured_params: dict[str, Any],
        timeout: float,
        faq_only: bool,
    ) -> dict[str, Any]:
        text = str(query or "").strip()
        if not text:
            return _result(available=True, message="检索关键词不能为空", query="")
        if not url:
            return _unavailable("知识检索服务未配置（缺少服务地址）", text)
        param = _search_param(
            text,
            user_code=str(user_code or "").strip(),
            configured=configured_params,
            force_faq=faq_only,
        )
        try:
            data = await self._post_form(url, param, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - 工具与路由统一降级
            logger.warning(
                "知识检索调用失败 url=%s keyword=%r: %s: %s",
                url,
                text[:100],
                type(exc).__name__,
                exc,
            )
            _record_search_failure(
                "faq" if faq_only else "knowledge", type(exc).__name__
            )
            return _unavailable("知识检索服务不可用，请稍后重试或基于已知信息作答", text)
        result = _parse_knowledge_response(data, query=text, faq_only=faq_only)
        if not result.get("available", False):
            _record_search_failure(
                "faq" if faq_only else "knowledge", "bad_response"
            )
        return result

    async def search_faq(
        self, query: str, *, user_code: str = ""
    ) -> dict[str, Any]:
        """FAQ 检索：只召回 FAQ 类型知识。"""
        config = self._config()
        return await self._search(
            query,
            user_code=user_code,
            url=config.faq_api_base_url(),
            configured_params=config.faq_params(),
            timeout=config.faq_timeout(),
            faq_only=True,
        )

    async def search_knowledge(
        self, query: str, *, user_code: str = ""
    ) -> dict[str, Any]:
        """知识库混合检索：返回命中片段与来源信息。"""
        config = self._config()
        return await self._search(
            query,
            user_code=user_code,
            url=config.knowledge_api_base_url(),
            configured_params=config.knowledge_params(),
            timeout=config.knowledge_timeout(),
            faq_only=False,
        )

    async def search_online(
        self, query: str, *, top_k: int = 5
    ) -> dict[str, Any]:
        """联网检索：POST JSON 到外部搜索服务。

        外部服务契约：请求 ``{"query": str, "top_k": int}``；响应
        ``{"results": [{"title": str, "url": str, "snippet": str}]}``。
        """
        text = str(query or "").strip()
        if not text:
            return _result(available=True, message="检索关键词不能为空", query="")
        settings = PlatformSettings.from_env()
        url = settings.online_search_api_base_url
        if not url:
            return _unavailable(
                "联网检索服务未配置（ONLINE_SEARCH_API_BASE_URL），当前不可用",
                text,
            )
        try:
            async with httpx.AsyncClient(
                timeout=settings.online_search_timeout_seconds,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    url, json={"query": text, "top_k": int(top_k)}
                )
                response.raise_for_status()
                data = response.json()
        except Exception as exc:  # noqa: BLE001 - 工具统一降级
            logger.warning(
                "联网检索调用失败 url=%s keyword=%r: %s: %s",
                url,
                text[:100],
                type(exc).__name__,
                exc,
            )
            _record_search_failure("online", type(exc).__name__)
            return _unavailable("联网检索服务不可用，请稍后重试或基于已知信息作答", text)
        raw_items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(raw_items, list):
            _record_search_failure("online", "bad_response")
            return _unavailable("联网检索服务返回格式不符合约定", text)
        items: list[dict[str, Any]] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            title = str(raw.get("title") or "").strip()
            link = str(raw.get("url") or "").strip()
            snippet = str(raw.get("snippet") or "").strip()
            if not title and not link:
                continue
            items.append({"title": title, "url": link, "snippet": snippet})
        message = "" if items else "未检索到相关联网结果"
        return _result(available=True, message=message, query=text, results=items)
