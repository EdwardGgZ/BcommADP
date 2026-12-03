"""平台能力注册为 SDK 运行期工具。

管理面仍走平台 HTTP API；运行面把 agent 真正需要调用的能力注册为
SDK local tool，由 runtime_control 触发 Agent 重建，对 SDK 完全可见。
"""

from __future__ import annotations

import logging
from typing import Any

from bocomagent.common.startup import StartupContext, StartupStep

from .store import get_product_repository

logger = logging.getLogger("bocomadp.agent_tools")

TOOL_NAME = "platform_knowledge_search"

KNOWLEDGE_SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "检索关键词"},
        "knowledge_base_id": {
            "type": "string",
            "description": "知识库 ID；为空则检索全部",
        },
    },
    "required": ["query"],
}


async def knowledge_search(
    query: str, knowledge_base_id: str = ""
) -> dict[str, Any]:
    """检索平台知识库，返回相关文档片段。"""
    filters = {"knowledge_base_id": knowledge_base_id} if knowledge_base_id else None
    documents = await get_product_repository().list(
        "knowledge_documents", filters=filters
    )
    # 向量检索尚未接入；保留契约，返回文档元信息供 agent 判断
    return {
        "query": query,
        "results": [
            {
                "document_id": doc["id"],
                "filename": doc.get("filename", ""),
                "knowledge_base_id": doc.get("knowledge_base_id", ""),
            }
            for doc in documents
        ],
        "total": len(documents),
    }


async def register_platform_tools(agent_codes: list[str] | None = None) -> None:
    """把平台运行期工具注册进 SDK；agent_codes 为空时只登记不绑定。"""
    from bocomagent.runtime_control import register_tool

    await register_tool(
        TOOL_NAME,
        knowledge_search,
        description="检索平台知识库中的文档，返回相关文档元信息",
        json_schema=KNOWLEDGE_SEARCH_SCHEMA,
        agent_codes=agent_codes,
    )
    logger.info("已注册 SDK 平台工具 %s，绑定 agent=%s", TOOL_NAME, agent_codes)


class PlatformToolsStartup(StartupStep):
    """配置快照与 runtime_control 就绪后注册平台工具。"""

    name = "bocomadp.platform_tools"
    description = "注册平台能力为 SDK 运行期工具"

    def order(self) -> int:
        # config.snapshot=400，runtime_control=1000
        return 1050

    async def init(self, ctx: StartupContext) -> None:
        # 只登记工具；绑定由 agent profile.localTools 配置项决定
        await register_platform_tools()
