"""平台侧 Agent CRUD 与 profile 服务，屏蔽 SDK manage 契约差异。

SDK 是 Agent 配置的唯一真源：标量字段写 ``/agents/{code}``，配置块与技能/
工具绑定写 ``/agents/{code}/profile``。平台只做字段与校验适配，不另存配置。
"""

from __future__ import annotations

import re
from typing import Any

from ..adapters import get_agent_config_policy, get_runtime_sync
from ..ids import (
    from_agent_code,
    is_builtin_agent,
    normalize_agent_code,
    to_agent_code,
)
from ..products.prompt_templates import (
    DEFAULT_TEMPLATE_ID,
    bind_agent_prompt_template,
    default_agent_prompt,
    get_agent_prompt_template_id,
    get_binding_map,
    get_prompt_template,
    validate_and_compose,
)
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

# 与 SDK manage/resources.py 的 _AGENT_WRITABLE 一致；不向 SDK 送它不认的列。
_SDK_WRITABLE = frozenset(_PLATFORM_TO_SDK.values())

# SDK 内部 id 不是平台身份，平台对外只暴露 agent_code。
_SDK_INTERNAL_KEYS = frozenset({"id", "agentId", "appId"})

_CAMEL_BOUNDARY = re.compile(r"(?<!^)(?=[A-Z])")

_COPYABLE_AGENT_FIELDS: tuple[str, ...] = (
    "name",
    "agent_type",
    "description",
    "system_prompt",
    "model_name",
    "scene_code",
    "local_tools",
    "config_json",
    "hitl",
    "status",
    "version",
    "is_default",
    "sort_order",
)


def _snake_key(key: str) -> str:
    return _CAMEL_BOUNDARY.sub("_", key).lower()


def _to_platform_keys(value: Any) -> Any:
    """SDK 驼峰契约 → 平台字段契约，并丢弃 SDK 内部身份列。"""
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if key in _SDK_INTERNAL_KEYS:
                continue
            snake = _snake_key(key)
            result[_SDK_TO_PLATFORM.get(snake, snake)] = _to_platform_keys(item)
        return result
    if isinstance(value, list):
        return [_to_platform_keys(item) for item in value]
    return value


class AgentService:
    """对外使用平台字段，内部调用 SDK manage API。

    ``repository`` 为平台产品仓储（``products.store``）；传入时用于读取
    提示词模板和持久化「智能体 → 模板」绑定。为兼容不涉及平台存储的调用方，
    未传入时仅使用内置默认模板做校验且不写绑定。
    """

    def __init__(self, client: ManageClient, repository: Any | None = None) -> None:
        self.client = client
        self.repository = repository

    async def _resolve_template_id(self, template_id: str) -> dict[str, Any]:
        return await get_prompt_template(
            template_id, repository=self.repository
        )

    async def _validate_prompt(
        self, template_id: str, system_prompt: Any
    ) -> tuple[str, str]:
        tid = str(template_id or "").strip() or DEFAULT_TEMPLATE_ID
        template = await self._resolve_template_id(tid)
        return tid, validate_and_compose(template, system_prompt)

    async def _bound_template_id(self, agent_code: str) -> str:
        if self.repository is None:
            return ""
        try:
            return await get_agent_prompt_template_id(
                agent_code, repository=self.repository
            )
        except Exception:  # noqa: BLE001 - 绑定读取失败不阻断详情读取
            return ""

    async def _bind_template(
        self, agent_code: str, template_id: str, *, operator: str = ""
    ) -> None:
        if self.repository is None or not template_id:
            return
        await bind_agent_prompt_template(
            agent_code,
            template_id,
            user_id=operator,
            repository=self.repository,
        )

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
        """SDK 资源字段转平台规范字段。"""
        platform_item = _to_platform_keys(item)
        code = platform_item.get("agent_code")
        if code:
            platform_item["agent_code"] = from_agent_code(str(code))
        return platform_item

    def to_sdk(self, payload: dict[str, Any]) -> dict[str, Any]:
        """平台字段转 SDK 资源字段；未知字段在边界直接拒绝。"""
        body: dict[str, Any] = {}
        for key, value in payload.items():
            if key == "agent_code":
                continue
            sdk_key = _PLATFORM_TO_SDK.get(key)
            if sdk_key is None or sdk_key not in _SDK_WRITABLE:
                raise AgentServiceError(f"SDK 不支持的 Agent 字段: {key}")
            body[sdk_key] = value
        if isinstance(body.get("local_tools"), list):
            from ..products.tool_names import normalize_tool_name

            body["local_tools"] = [
                normalize_tool_name(str(name)) for name in body["local_tools"]
            ]
        if "config_json" in body:
            raw = body["config_json"]
            if raw is None:
                raw = {}
            try:
                body["config_json"] = get_agent_config_policy().validate(
                    raw, agent_code=str(payload.get("agent_code") or "")
                )
            except ValueError as exc:
                raise AgentServiceError(str(exc)) from exc
        return body

    @staticmethod
    def _skill_codes(skills: Any) -> list[str]:
        if not isinstance(skills, list):
            raise AgentServiceError("skills 必须是字符串数组")
        codes: list[str] = []
        for item in skills:
            if isinstance(item, str) and item.strip():
                codes.append(item.strip())
            elif isinstance(item, dict) and isinstance(item.get("skill_code"), str):
                codes.append(item["skill_code"].strip())
            else:
                raise AgentServiceError("skills 项必须是 skill_code 或 {skill_code: ...}")
        return codes

    @staticmethod
    def _tool_entries(tools: Any) -> list[Any]:
        if not isinstance(tools, list):
            raise AgentServiceError("tools 必须是数组")
        entries: list[Any] = []
        for item in tools:
            if isinstance(item, str) and item.strip():
                entries.append(item.strip())
                continue
            if not isinstance(item, dict) or not isinstance(item.get("tool_code"), str):
                raise AgentServiceError("tools 项必须是 tool_code 或 {tool_code, tool_filter}")
            entry: dict[str, Any] = {"tool_code": item["tool_code"].strip()}
            if "tool_filter" in item:
                entry["tool_filter"] = item["tool_filter"]
            entries.append(entry)
        return entries

    async def list_agents(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        keyword: str | None = None,
        owner: str | None = None,
    ) -> dict[str, Any]:
        """列出用户可见的 Agent；平台内置智能体不进入任何列表。

        ``owner`` 非空时只返回 ``created_by == owner`` 的智能体（归档 owner
        隔离口径，与 SDK 列表接口互补）。SDK 列表接口不支持排除内置项，
        因此先取全量再过滤，最后按平台分页参数切片，保证 ``total`` 与可见项一致。
        """
        result = await self.client.list_agents(
            limit=1000, offset=0, keyword=keyword
        )
        items, _ = self._extract_items(result)
        # 先把 SDK 契约统一转换为平台契约（agentCode → agent_code），
        # 再按规范字段过滤，避免对原始字典做双形态猜测。
        platform_items = [self.to_platform(item) for item in items]
        visible = [
            item for item in platform_items
            if not is_builtin_agent(item.get("agent_code"))
        ]
        if owner is not None:
            visible = [
                item
                for item in visible
                if str(item.get("created_by") or "").strip() == owner
            ]
        start = max(offset, 0)
        end = start + max(limit, 0)
        page = visible[start:end]
        if self.repository is not None and page:
            try:
                binding_map = await get_binding_map(
                    self.repository,
                    [str(item.get("agent_code") or "") for item in page],
                )
            except Exception:  # noqa: BLE001 - 绑定读取失败不阻断列表
                binding_map = {}
            for item in page:
                item["prompt_template_id"] = binding_map.get(
                    str(item.get("agent_code") or ""), ""
                )
        return {"total": len(visible), "items": page}

    async def get_agent(self, agent_code: str) -> dict[str, Any]:
        normalized = normalize_agent_code(agent_code)
        result = await self.client.get_agent(normalized)
        item = self.to_platform(self._unwrap_item(result))
        if self.repository is not None:
            item["prompt_template_id"] = await self._bound_template_id(normalized)
        return item

    async def create_agent(
        self,
        agent_code: str,
        payload: dict[str, Any],
        *,
        operator: str | None = None,
    ) -> dict[str, Any]:
        normalized = normalize_agent_code(agent_code)
        body = dict(payload)
        requested_template_id = str(
            body.pop("prompt_template_id", "") or ""
        ).strip()
        template_id = ""
        composed_prompt: str | None = None
        if not is_builtin_agent(normalized):
            template_id = requested_template_id or DEFAULT_TEMPLATE_ID
            template_id, composed_prompt = await self._validate_prompt(
                template_id, body.get("system_prompt")
            )
            body["system_prompt"] = composed_prompt
        result = await self.client.create_agent(
            normalized, self.to_sdk(body), operator=operator
        )
        await get_runtime_sync().reload_agent(normalized)
        item = self.to_platform(self._unwrap_item(result))
        if composed_prompt is not None:
            # SDK 响应未回传提示词时补全，保证前端拿到的是实际生效的完整提示词
            item["system_prompt"] = composed_prompt
        if template_id:
            await self._bind_template(
                normalized, template_id, operator=operator or ""
            )
        item["prompt_template_id"] = template_id
        return item

    async def update_agent(
        self, agent_code: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        normalized = normalize_agent_code(agent_code)
        body = dict(payload)
        requested_template_id = str(
            body.pop("prompt_template_id", "") or ""
        ).strip()
        builtin = is_builtin_agent(normalized)
        existing_template_id = (
            "" if builtin else await self._bound_template_id(normalized)
        )
        template_id = existing_template_id
        composed_prompt: str | None = None
        if not builtin:
            if "system_prompt" in body:
                unchanged_legacy = False
                if not requested_template_id and not existing_template_id:
                    # 前端常整包提交（含原 system_prompt）。历史未绑定模板的智能体
                    # 若提示词与当前一致，视为未修改提示词，放行且不建立绑定。
                    current = await self.get_agent(normalized)
                    if str(body.get("system_prompt") or "") == str(
                        current.get("system_prompt") or ""
                    ):
                        unchanged_legacy = True
                        template_id = ""
                if not unchanged_legacy:
                    template_id = (
                        requested_template_id
                        or existing_template_id
                        or DEFAULT_TEMPLATE_ID
                    )
                    template_id, composed_prompt = await self._validate_prompt(
                        template_id, body.get("system_prompt")
                    )
                    body["system_prompt"] = composed_prompt
            elif requested_template_id:
                template_id = requested_template_id
                current = await self.get_agent(normalized)
                template_id, composed_prompt = await self._validate_prompt(
                    template_id, current.get("system_prompt")
                )
                body["system_prompt"] = composed_prompt
        result = await self.client.update_agent(
            normalized, self.to_sdk(body)
        )
        await get_runtime_sync().reload_agent(normalized)
        item = self.to_platform(self._unwrap_item(result))
        if composed_prompt is not None:
            item["system_prompt"] = composed_prompt
        elif not item.get("system_prompt"):
            # SDK 更新响应未回传完整字段时补读当前提示词，避免前端误清空编辑区
            try:
                current = await self.get_agent(normalized)
                if current.get("system_prompt"):
                    item["system_prompt"] = current["system_prompt"]
            except Exception:  # noqa: BLE001 - 补全失败不阻断更新响应
                pass
        if template_id and not builtin:
            if requested_template_id or not existing_template_id:
                await self._bind_template(normalized, template_id)
        item["prompt_template_id"] = template_id
        return item

    async def get_profile(self, agent_code: str) -> dict[str, Any]:
        normalized = normalize_agent_code(agent_code)
        result = await self.client.get_profile(normalized)
        if not isinstance(result, dict):
            raise AgentServiceError("unexpected manage profile response")
        profile = _to_platform_keys(result)
        if self.repository is not None:
            profile["prompt_template_id"] = await self._bound_template_id(
                normalized
            )
        return profile

    async def update_profile(
        self, agent_code: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """按 SDK profile 的语义写配置块/技能/工具，未出现的键保持不变。"""
        body: dict[str, Any] = {}
        for key, value in payload.items():
            if key == "config":
                try:
                    body["config"] = get_agent_config_policy().validate(
                        value, agent_code=agent_code
                    )
                except ValueError as exc:
                    raise AgentServiceError(str(exc)) from exc
            elif key == "skills":
                body["skills"] = self._skill_codes(value)
            elif key == "tools":
                body["tools"] = self._tool_entries(value)
            else:
                raise AgentServiceError(f"SDK profile 不支持的字段: {key}")
        result = await self.client.update_profile(
            normalize_agent_code(agent_code), body
        )
        if not isinstance(result, dict):
            raise AgentServiceError("unexpected manage profile response")
        await get_runtime_sync().reload_agent(normalize_agent_code(agent_code))
        return _to_platform_keys(result)

    async def delete_agent(self, agent_code: str) -> Any:
        normalized = normalize_agent_code(agent_code)
        result = await self.client.delete_agent(normalized)
        await get_runtime_sync().reload_agent(normalized)
        return result

    async def copy_agent(
        self,
        source_agent_code: str,
        new_agent_code: str,
        overrides: dict[str, Any] | None = None,
        *,
        operator: str | None = None,
    ) -> dict[str, Any]:
        source = await self.get_agent(source_agent_code)
        payload = {
            key: source[key] for key in _COPYABLE_AGENT_FIELDS if key in source
        }
        overrides_body = dict(overrides or {})
        if not str(payload.get("system_prompt") or "").strip():
            payload["system_prompt"] = default_agent_prompt(
                str(payload.get("name") or new_agent_code or ""),
                str(payload.get("description") or ""),
            )
        template_id = str(
            overrides_body.pop("prompt_template_id", "") or ""
        ).strip()
        if not template_id:
            template_id = str(
                source.get("prompt_template_id") or ""
            ).strip() or DEFAULT_TEMPLATE_ID
        if overrides_body:
            payload.update(overrides_body)
        payload["prompt_template_id"] = template_id
        return await self.create_agent(
            to_agent_code(new_agent_code), payload, operator=operator
        )
