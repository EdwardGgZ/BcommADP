"""平台自定义知识库实现。

委托 ``SearchService`` 走行内 ``REQ_MESSAGE`` 检索协议，封装为框架中立的
``KnowledgePort``；``get_knowledge_port`` 按 ``capabilities`` 的 ``knowledge``
后端分派，新增检索后端只需在分派表中登记，业务调用方不变。
"""

from __future__ import annotations

from typing import Any

from ..sdk.ports import KnowledgePort
from ..services.search_service import SearchService


class PlatformKnowledgePort:
    """``KnowledgePort`` 的平台实现，委托 ``SearchService``。"""

    def __init__(self, service: SearchService | None = None) -> None:
        self._service = service

    def _get_service(self) -> SearchService:
        return self._service or SearchService()

    async def search_knowledge(
        self, query: str, *, user_code: str = ""
    ) -> dict[str, Any]:
        return await self._get_service().search_knowledge(
            query, user_code=user_code
        )

    async def search_faq(
        self, query: str, *, user_code: str = ""
    ) -> dict[str, Any]:
        return await self._get_service().search_faq(query, user_code=user_code)
