"""平台侧 Agent CRUD 服务，屏蔽 SDK manage 资源字段差异。"""

from __future__ import annotations

from typing import Any

from ..ids import from_agent_code, normalize_agent_id, to_agent_code
from ..sdk.manage_client import ManageClient


class AgentServiceError(ValueError):
    """Agent 服务层参数或响应异常。"""


_PLATFORM_TO_SDK: dict[str, str] = {
    "name": "agent_name",
    "agent_type": "agent_type",
    "description": "description",
    "model_name": "model_name",
    "scene_code": "scene_code",
    "system_prompt": "system_prompt",
    "local_tools": "local_tools",
    "hitl": "hitl",
    "config_json": "config_json",
    "status": "status",
    "version": "version",
    "is_default": "is_default",
    "sort_order": "sort_order",
    "is_deleted": "is_deleted",
}

_SDK_TO_PLATFORM = {sdk: platform for platform, sdk in _PLATFORM_TO_SDK.items()}


class AgentService:
    """对外使用平台字段，内部调用 SDK manage API。"""

    def __init__(self, client: ManageClient) -> None:
        self.client = client

    @staticmethod
    def _unwrap_item(result: Any) -> dict[str, Any]:
        if isinstance(result, dict):
            item = result.get("item")
            if isinstance(item, dict):
                return dict(item)
            return dict(result)
        raise AgentServiceError("unexpected manage API response")

    @staticmethod
    def _extract_items(result: Any) -> tuple[list[dict[str, Any]], int]:
        if not isinstance(result, dict):
            raise AgentServiceError("unexpected manage API response")
        raw_items = result.get("items", [])
        if not isinstance(raw_items, list):
            raise AgentServiceError("manage API items must be a list")
        items = [dict(item) for item in raw_items if isinstance(item, dict)]
        total = result.get("total", len(items))
        return items, int(total)

    def to_platform(self, item: dict[str, Any]) -> dict[str, Any]:
        """SDK 资源字段转平台字段。"""
        platform_item = {
            _SDK_TO_PLATFORM.get(key, key): value
            for key, value in item.items()
        }
        code = platform_item.get("agent_code") or platform_item.get("agent_id")
        if code:
            platform_item["agent_id"] = from_agent_code(str(code))
        platform_item.pop("agent_code", None)
        return platform_item

    def to_sdk(self, payload: dict[str, Any]) -> dict[str, Any]:
        """平台字段转 SDK 资源字段。"""
        body: dict[str, Any] = {}
        for key, value in payload.items():
            if key in {"agent_id", "agent_code"}:
                continue
            body[_PLATFORM_TO_SDK.get(key, key)] = value
        return body

    async def list_agents(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        keyword: str | None = None,
    ) -> dict[str, Any]:
        result = await self.client.list_agents(
            limit=limit, offset=offset, keyword=keyword
        )
        items, total = self._extract_items(result)
        return {"total": total, "items": [self.to_platform(i) for i in items]}

    async def get_agent(self, agent_id: str) -> dict[str, Any]:
        normalized = normalize_agent_id(agent_id)
        result = await self.client.get_agent(normalized)
        return self.to_platform(self._unwrap_item(result))

    async def create_agent(
        self, agent_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        normalized = normalize_agent_id(agent_id)
        result = await self.client.create_agent(
            normalized, self.to_sdk(payload)
        )
        return self.to_platform(self._unwrap_item(result))

    async def update_agent(
        self, agent_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        normalized = normalize_agent_id(agent_id)
        result = await self.client.update_agent(
            normalized, self.to_sdk(payload)
        )
        return self.to_platform(self._unwrap_item(result))

    async def delete_agent(self, agent_id: str) -> Any:
        return await self.client.delete_agent(normalize_agent_id(agent_id))

    async def copy_agent(
        self,
        source_agent_id: str,
        new_agent_id: str,
        overrides: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        source = await self.get_agent(source_agent_id)
        payload = {
            key: value
            for key, value in source.items()
            if key
            not in {
                "agent_id",
                "created_time",
                "updated_time",
                "create_time",
                "update_time",
            }
        }
        if overrides:
            payload.update(overrides)
        return await self.create_agent(to_agent_code(new_agent_id), payload)
