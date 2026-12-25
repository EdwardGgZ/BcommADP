"""平台编排配置：直接以 SDK 意图（intent_node + intent_skill_mapping）为真源。

SDK 的 ``pattern_type`` / ``sub_agent_names`` / ``max_rounds`` 存在意图节点上，
主控或规划智能体存在意图-技能映射的 ``agent`` 字段上。平台不维护第二套编排表，
只做字段转换、模式白名单校验与引用校验；写入经 manage API 触发热更新。
"""

from __future__ import annotations

import json
import logging
import re
import secrets
from typing import Any

from fastapi import HTTPException, Request
from pydantic.alias_generators import to_snake

from ..config import SdkAdapterSettings
from ..ids import InvalidAgentCodeError, normalize_agent_code
from ..scenarios import UNSCOPED_SCENE, NamingError, normalize_scene_code
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError
from .identity import platform_router
from .ownership import OwnershipError, request_scope
from .store import get_product_repository, new_id, now_iso

router = platform_router(
    prefix="/platform/orchestrations", tags=["platform-orchestration"]
)
logger = logging.getLogger("bocomadp.orchestration")

SINGLE_AGENT = "SINGLE_AGENT"

# SDK 聊天前端开放、且可仅靠配置落库执行的 7 种编排模式。
PATTERN_METADATA: tuple[dict[str, Any], ...] = (
    {
        "value": "ROUTING",
        "label": "智能路由",
        "hint": "主智能体先判断，再从参与方中挑选一个执行",
        "min_agents": 1,
    },
    {
        "value": "PIPELINE_SEQUENTIAL",
        "label": "顺序流水",
        "hint": "参与方按顺序执行，前一步输出作为下一步输入",
        "min_agents": 1,
    },
    {
        "value": "PIPELINE_PARALLEL",
        "label": "并行分析",
        "hint": "参与方同时分析，结果按顺序合并为一份回答",
        "min_agents": 1,
    },
    {
        "value": "PIPELINE_LOOP",
        "label": "循环迭代",
        "hint": "同一组参与方循环执行，默认最多 3 轮",
        "min_agents": 1,
    },
    {
        "value": "MSGHUB",
        "label": "群聊广播",
        "hint": "参与方在同一群聊中轮流发言并共享上下文",
        "min_agents": 2,
        "supports_max_rounds": True,
    },
    {
        "value": "DEBATE",
        "label": "辩论裁决",
        "hint": "参与方辩论，主智能体作为裁判输出结论",
        "min_agents": 2,
        "supports_max_rounds": True,
    },
    {
        "value": "TODO_LIST",
        "label": "任务分解",
        "hint": "主智能体拆解任务，分配给参与方执行后汇总",
        "min_agents": 1,
    },
)

EXECUTABLE_PATTERNS = frozenset(item["value"] for item in PATTERN_METADATA)
MIN_SUB_AGENTS = {
    item["value"]: int(item.get("min_agents", 1)) for item in PATTERN_METADATA
}
MAX_ROUNDS_PATTERNS = frozenset({"MSGHUB", "DEBATE"})
PREASSEMBLED_PATTERNS = frozenset({"SUPERVISOR", "GRAPH"})

INTENT_TYPE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")


class OrchestrationError(ValueError):
    """编排配置非法或依赖调用失败。"""

    def __init__(self, detail: str, status_code: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _client() -> ManageClient:
    return ManageClient(SdkAdapterSettings.from_env())


def _manage_detail(raw: str) -> str:
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return str(raw)
    detail = data.get("detail", data) if isinstance(data, dict) else data
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("code") or detail)
    return str(detail)


def _raise_manage(exc: ManageClientError) -> None:
    status = exc.status_code if exc.status_code in (400, 404, 409) else 502
    raise OrchestrationError(_manage_detail(exc.detail), status_code=status) from exc


def _normalize_code(value: Any, *, field: str) -> str:
    try:
        return normalize_agent_code(value)
    except InvalidAgentCodeError as exc:
        raise OrchestrationError(f"{field} 非法：{exc}") from exc


def _normalize_names(value: Any, *, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise OrchestrationError(f"{field} 必须是字符串数组")
    result: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text and text not in result:
            result.append(text)
    return result


def _normalize_pattern(value: Any) -> str:
    pattern = str(value or "").strip().upper()
    if pattern == SINGLE_AGENT:
        raise OrchestrationError("SINGLE_AGENT 是单智能体模式，不是编排模式")
    if pattern in PREASSEMBLED_PATTERNS:
        raise OrchestrationError(
            f"{pattern} 依赖启动期预装配实例，不能通过平台配置直接创建或编辑"
        )
    if pattern not in EXECUTABLE_PATTERNS:
        available = " / ".join(sorted(EXECUTABLE_PATTERNS))
        raise OrchestrationError(f"未知编排模式：{pattern}（可选：{available}）")
    return pattern


def _generate_intent_type(existing: set[str]) -> str:
    for _ in range(5):
        candidate = f"ORCH.{secrets.token_hex(4).upper()}"
        if candidate not in existing:
            return candidate
    raise OrchestrationError("intent_type 生成冲突，请重试", status_code=409)


class OrchestrationService:
    """SDK 意图资源的编排适配服务。"""

    def __init__(
        self,
        client: ManageClient,
        agent_service: AgentService | None = None,
        repository: Any = None,
    ) -> None:
        self.client = client
        self.agent_service = agent_service or AgentService(client)
        self._repository = repository

    def _repo(self) -> Any:
        if self._repository is None:
            self._repository = get_product_repository()
        return self._repository

    async def _owned_intent_types(self, owner: str) -> set[str]:
        rows = await self._repo().list(
            "orchestration_owners", filters={"user_id": owner}
        )
        return {
            str(row.get("intent_type") or "")
            for row in rows
            if str(row.get("intent_type") or "")
        }

    async def _owner_scenes(self) -> dict[str, str]:
        """编排 intent_type → 平台侧场景码（编排归属真源）。"""
        rows = await self._repo().list("orchestration_owners")
        return {
            str(row.get("intent_type") or ""): str(row.get("scene_code") or "")
            for row in rows
            if str(row.get("intent_type") or "")
        }

    async def owner_of(self, intent_type: str) -> str:
        """编排创建者；无归属记录返回空串。"""
        rows = await self._repo().list(
            "orchestration_owners", filters={"intent_type": intent_type}
        )
        return str(rows[0].get("user_id") or "") if rows else ""

    async def _record_owner(
        self, intent_type: str, operator: str, scene_code: str
    ) -> None:
        await self._repo().insert(
            "orchestration_owners",
            {
                "id": new_id(),
                "user_id": operator,
                "intent_type": intent_type,
                "scene_code": scene_code,
                "payload": {},
                "created_at": now_iso(),
                "updated_at": now_iso(),
            },
        )

    async def _update_owner_scene(
        self, intent_type: str, scene_code: str
    ) -> None:
        for row in await self._repo().list(
            "orchestration_owners", filters={"intent_type": intent_type}
        ):
            await self._repo().update(
                "orchestration_owners", row["id"], {"scene_code": scene_code}
            )

    async def _scene_of(self, intent_type: str) -> str:
        rows = await self._repo().list(
            "orchestration_owners", filters={"intent_type": intent_type}
        )
        return str(rows[0].get("scene_code") or "") if rows else ""

    async def scene_of(self, intent_type: str) -> str:
        """编排归属场景码（供并发配置校验目标归属）。"""
        return await self._scene_of(intent_type)

    async def _delete_owner(self, intent_type: str) -> None:
        for row in await self._repo().list(
            "orchestration_owners", filters={"intent_type": intent_type}
        ):
            await self._repo().delete("orchestration_owners", row["id"])

    async def _ensure_owned(
        self, intent_type: str, operator: str | None, *, include_all: bool
    ) -> None:
        if operator is None or include_all:
            return
        owner = await self.owner_of(intent_type)
        if owner != operator:
            raise OrchestrationError(
                f"当前用户无权访问编排：{intent_type}", status_code=403
            )

    @staticmethod
    def _items(response: Any) -> list[dict[str, Any]]:
        """读取 SDK 资源列表，并把读接口的驼峰契约归一到平台 snake 契约。

        SDK manage 读接口经 ``camel_keys`` 返回驼峰，写入接口用 DB snake 列名；
        平台内部统一 snake，转换只在读取边界发生一次。
        """
        if not isinstance(response, dict):
            return []
        items = response.get("items") or []
        return [
            {to_snake(str(key)): value for key, value in item.items()}
            for item in items
            if isinstance(item, dict)
        ]

    async def _raw_intents(self) -> list[dict[str, Any]]:
        try:
            return self._items(
                await self.client.list_resources("intents", limit=1000)
            )
        except ManageClientError as exc:
            _raise_manage(exc)

    async def _mappings(self) -> dict[str, dict[str, Any]]:
        try:
            rows = self._items(
                await self.client.list_resources(
                    "intent-skill-mappings", limit=1000
                )
            )
        except ManageClientError as exc:
            _raise_manage(exc)
        return {
            str(row.get("intent_type") or ""): row
            for row in rows
        }

    async def _agents(
        self, *, owner: str | None = None
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        kwargs: dict[str, Any] = {"limit": 1000}
        if owner is not None:
            kwargs["owner"] = owner
        try:
            response = await self.agent_service.list_agents(**kwargs)
        except (ManageClientError, AgentServiceError) as exc:
            if isinstance(exc, ManageClientError):
                _raise_manage(exc)
            raise OrchestrationError(str(exc), status_code=400) from exc
        items = list(response.get("items") or [])
        return items, {
            str(item.get("agent_code") or ""): item for item in items
        }

    @staticmethod
    def _view(
        item: dict[str, Any],
        mapping: dict[str, Any] | None,
        agents: dict[str, dict[str, Any]],
        scene_code: str = "",
    ) -> dict[str, Any]:
        sub_agents = [
            str(code)
            for code in (item.get("sub_agent_names") or [])
            if str(code or "").strip()
        ]
        agent_code = str((mapping or {}).get("agent") or "")
        participants = []
        for code in sub_agents:
            profile = agents.get(code) or {}
            participants.append({
                "agent_code": code,
                "name": str(profile.get("name") or code),
                "description": str(profile.get("description") or ""),
            })
        main_profile = agents.get(agent_code) or {}
        return {
            "intent_type": str(item.get("intent_type") or ""),
            "name": str(item.get("intent_name") or ""),
            "scene_code": scene_code or UNSCOPED_SCENE,
            "category": str(item.get("category") or ""),
            "description": str(item.get("description") or ""),
            "parent_code": item.get("parent_code"),
            "level": item.get("level", 1),
            "typical_questions": list(item.get("typical_questions") or []),
            "pattern_type": str(item.get("pattern_type") or SINGLE_AGENT),
            "sub_agent_names": sub_agents,
            "participants": participants,
            "max_rounds": item.get("max_rounds"),
            "agent": agent_code,
            "main_agent": {
                "agent_code": agent_code,
                "name": str(main_profile.get("name") or agent_code),
                "description": str(main_profile.get("description") or ""),
            }
            if agent_code
            else None,
            "status": item.get("status", 1),
            "sort_order": item.get("sort_order", 0),
            "created_time": item.get("created_time"),
            "updated_time": item.get("updated_time"),
        }

    @staticmethod
    def is_orchestration(item: dict[str, Any]) -> bool:
        pattern = str(item.get("pattern_type") or "").strip().upper()
        return bool(pattern) and pattern != SINGLE_AGENT

    async def list_orchestrations(
        self, *, keyword: str | None = None, owner: str | None = None
    ) -> dict[str, Any]:
        intents = await self._raw_intents()
        mappings = await self._mappings()
        _, agents = await self._agents(owner=owner)
        owned = await self._owned_intent_types(owner) if owner is not None else None
        scenes = await self._owner_scenes()
        items: list[dict[str, Any]] = []
        for item in intents:
            if not self.is_orchestration(item):
                continue
            code = str(item.get("intent_type") or "")
            if owned is not None and code not in owned:
                continue
            view = self._view(item, mappings.get(code), agents, scenes.get(code, ""))
            if keyword:
                needle = keyword.lower()
                haystack = " ".join(
                    [view["intent_type"], view["name"], view["description"]]
                ).lower()
                if needle not in haystack:
                    continue
            items.append(view)
        items.sort(
            key=lambda row: (
                int(row.get("sort_order") or 0),
                str(row.get("intent_type") or ""),
            )
        )
        return {"items": items, "total": len(items)}

    async def _find(
        self, intent_type: str, *, owner: str | None = None
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, dict[str, Any]]]:
        normalized = str(intent_type or "").strip()
        intents = await self._raw_intents()
        mappings = await self._mappings()
        _, agents = await self._agents(owner=owner)
        item = next(
            (
                row
                for row in intents
                if str(row.get("intent_type") or "")
                == normalized
            ),
            None,
        )
        return item, mappings.get(normalized), agents

    async def get_orchestration(
        self,
        intent_type: str,
        *,
        operator: str | None = None,
        include_all: bool = False,
    ) -> dict[str, Any]:
        agent_scope = None if (operator is None or include_all) else operator
        item, mapping, agents = await self._find(intent_type, owner=agent_scope)
        if item is None or not self.is_orchestration(item):
            raise OrchestrationError(f"编排不存在：{intent_type}", status_code=404)
        await self._ensure_owned(intent_type, operator, include_all=include_all)
        return self._view(item, mapping, agents, await self._scene_of(intent_type))

    def _normalize_payload(
        self,
        payload: dict[str, Any],
        *,
        existing: dict[str, Any] | None,
        existing_intent: dict[str, Any] | None,
        agents: dict[str, dict[str, Any]],
        existing_intent_types: set[str],
    ) -> tuple[dict[str, Any], str]:
        def pick(key: str, default: Any = None) -> Any:
            if key in payload:
                return payload[key]
            return default

        intent_type = str(
            (existing_intent or {}).get("intent_type")
            or pick("intent_type", "")
        ).strip()
        if not intent_type:
            intent_type = _generate_intent_type(existing_intent_types)
        if not INTENT_TYPE_PATTERN.fullmatch(intent_type):
            raise OrchestrationError(
                "intent_type 仅支持字母、数字、点、下划线和连字符，长度不超过 200"
            )
        if existing is None and intent_type in existing_intent_types:
            raise OrchestrationError(f"编排已存在：{intent_type}", status_code=409)

        name = str(pick("name", (existing or {}).get("name", "")) or "").strip()
        if not name:
            raise OrchestrationError("编排名称不能为空")

        try:
            scene_code = normalize_scene_code(
                str(pick("scene_code", (existing or {}).get("scene_code", "")) or "")
            )
        except NamingError as exc:
            raise OrchestrationError(f"scene_code 非法：{exc}") from exc

        pattern = _normalize_pattern(
            pick("pattern_type", (existing or {}).get("pattern_type", ""))
        )

        raw_sub_agents = pick(
            "sub_agent_names", (existing or {}).get("sub_agent_names", [])
        )
        sub_agents = [
            _normalize_code(code, field="参与方智能体")
            for code in _normalize_names(raw_sub_agents, field="sub_agent_names")
        ]
        if not sub_agents:
            raise OrchestrationError("编排至少需要一个参与方智能体")
        min_agents = MIN_SUB_AGENTS.get(pattern, 1)
        if len(sub_agents) < min_agents:
            raise OrchestrationError(f"{pattern} 至少需要 {min_agents} 个参与方智能体")
        missing = [code for code in sub_agents if code not in agents]
        if missing:
            raise OrchestrationError(f"参与方智能体不存在：{', '.join(missing)}")

        agent_raw = pick("agent", (existing or {}).get("agent", ""))
        agent = normalize_agent_code(agent_raw) if str(agent_raw or "").strip() else ""
        if not agent:
            if pattern == "TODO_LIST":
                raise OrchestrationError("TODO_LIST 需要指定规划主智能体")
            agent = sub_agents[0]
        if agent not in agents:
            raise OrchestrationError(f"主智能体不存在：{agent}")

        max_rounds = pick("max_rounds", (existing or {}).get("max_rounds"))
        if max_rounds in ("", None):
            max_rounds = None
        else:
            try:
                max_rounds = int(max_rounds)
            except (TypeError, ValueError) as exc:
                raise OrchestrationError("max_rounds 必须为整数") from exc
            if max_rounds < 1:
                raise OrchestrationError("max_rounds 必须大于 0")
            if pattern not in MAX_ROUNDS_PATTERNS:
                raise OrchestrationError("max_rounds 仅适用于 MSGHUB / DEBATE")

        try:
            level = int(pick("level", (existing or {}).get("level", 1) or 1))
            status = int(pick("status", (existing or {}).get("status", 1)))
            sort_order = int(
                pick("sort_order", (existing or {}).get("sort_order", 0) or 0)
            )
        except (TypeError, ValueError) as exc:
            raise OrchestrationError("level/status/sort_order 必须为整数") from exc

        fields = {
            "intent_type": intent_type,
            "name": name,
            "scene_code": scene_code,
            "category": str(pick("category", (existing or {}).get("category", "")) or "").strip(),
            "description": str(
                pick("description", (existing or {}).get("description", "")) or ""
            ).strip(),
            "parent_code": pick(
                "parent_code", (existing or {}).get("parent_code")
            )
            or None,
            "level": level,
            "typical_questions": _normalize_names(
                pick(
                    "typical_questions",
                    (existing or {}).get("typical_questions", []),
                ),
                field="typical_questions",
            ),
            "pattern_type": pattern,
            "sub_agent_names": sub_agents,
            "max_rounds": max_rounds,
            "agent": agent,
            "status": status,
            "sort_order": sort_order,
        }
        return fields, agent

    @staticmethod
    def _sdk_intent_payload(fields: dict[str, Any]) -> dict[str, Any]:
        body = {
            "intent_type": fields["intent_type"],
            "intent_name": fields["name"],
            "category": fields["category"],
            "description": fields["description"],
            "parent_code": fields["parent_code"],
            "level": fields["level"],
            "typical_questions": fields["typical_questions"],
            "pattern_type": fields["pattern_type"],
            "sub_agent_names": fields["sub_agent_names"],
            "max_rounds": fields["max_rounds"],
            "status": fields["status"],
            "sort_order": fields["sort_order"],
        }
        return body

    async def create_orchestration(
        self,
        payload: dict[str, Any],
        *,
        operator: str | None = None,
        include_all: bool = False,
    ) -> dict[str, Any]:
        intents = await self._raw_intents()
        existing_types = {
            str(item.get("intent_type") or "")
            for item in intents
        }
        agent_scope = None if (operator is None or include_all) else operator
        _, agents = await self._agents(owner=agent_scope)
        fields, agent = self._normalize_payload(
            payload,
            existing=None,
            existing_intent=None,
            agents=agents,
            existing_intent_types=existing_types,
        )
        intent_type = fields["intent_type"]
        if intent_type in existing_types:
            raise OrchestrationError(f"编排已存在：{intent_type}", status_code=409)
        try:
            await self.client.create_resource(
                "intents", self._sdk_intent_payload(fields)
            )
        except ManageClientError as exc:
            _raise_manage(exc)
        try:
            await self.client.create_resource(
                "intent-skill-mappings",
                {
                    "intent_type": intent_type,
                    "agent": agent,
                    "skills": [],
                    "strategy_priority": {
                        "core": [],
                        "secondary": [],
                        "supplementary": [],
                    },
                },
            )
        except ManageClientError as exc:
            try:
                await self.client.delete_resource("intents", intent_type)
            except ManageClientError:
                pass
            _raise_manage(exc)
        if operator is not None:
            try:
                await self._record_owner(
                    intent_type, operator, fields["scene_code"]
                )
            except Exception:
                try:
                    await self.client.delete_resource(
                        "intent-skill-mappings", intent_type
                    )
                except ManageClientError:
                    pass
                try:
                    await self.client.delete_resource("intents", intent_type)
                except ManageClientError:
                    pass
                raise
        return await self.get_orchestration(intent_type)

    async def update_orchestration(
        self,
        intent_type: str,
        payload: dict[str, Any],
        *,
        operator: str | None = None,
        include_all: bool = False,
    ) -> dict[str, Any]:
        agent_scope = None if (operator is None or include_all) else operator
        item, mapping, agents = await self._find(intent_type, owner=agent_scope)
        if item is None or not self.is_orchestration(item):
            raise OrchestrationError(f"编排不存在：{intent_type}", status_code=404)
        await self._ensure_owned(intent_type, operator, include_all=include_all)
        existing = self._view(
            item, mapping, agents, await self._scene_of(intent_type)
        )
        intents = await self._raw_intents()
        existing_types = {
            str(row.get("intent_type") or "")
            for row in intents
        }
        fields, agent = self._normalize_payload(
            payload,
            existing=existing,
            existing_intent=item,
            agents=agents,
            existing_intent_types=existing_types,
        )
        body = self._sdk_intent_payload(fields)
        body.pop("intent_type", None)
        body["agent"] = agent
        try:
            await self.client.update_resource("intents", intent_type, payload=body)
        except ManageClientError as exc:
            _raise_manage(exc)
        await self._update_owner_scene(intent_type, fields["scene_code"])
        return await self.get_orchestration(intent_type)

    async def delete_orchestration(
        self,
        intent_type: str,
        *,
        operator: str | None = None,
        include_all: bool = False,
    ) -> None:
        item, _, _ = await self._find(intent_type)
        if item is None or not self.is_orchestration(item):
            raise OrchestrationError(f"编排不存在：{intent_type}", status_code=404)
        await self._ensure_owned(intent_type, operator, include_all=include_all)
        try:
            await self.client.delete_resource("intents", intent_type)
        except ManageClientError as exc:
            _raise_manage(exc)
        await self._delete_owner(intent_type)
        await self._purge_concurrency_limit(intent_type)

    async def _purge_concurrency_limit(self, intent_type: str) -> None:
        """清除编排的并发真源与运行时资源；失败不影响编排删除主流程。"""
        from ..adapters.bocomagent.concurrency import concurrency_config
        from ..adapters.bocomagent.workspace.workspace_k8s import (
            cleanup_orchestration_pool,
        )

        try:
            repo = self._repo()
            for record in await repo.list(
                "concurrency_limits",
                filters={
                    "target_type": "orchestration",
                    "target_code": intent_type,
                },
            ):
                await repo.delete("concurrency_limits", record["id"])
        except Exception:  # noqa: BLE001 - 平台记录清理失败不影响删除
            logger.warning(
                "purge orchestration concurrency records failed (intent=%s)",
                intent_type,
                exc_info=True,
            )
        try:
            await concurrency_config.release_runtime(
                intent_type, target_type="orchestration"
            )
        except Exception:  # noqa: BLE001 - 并发热层回收失败不影响删除
            logger.warning(
                "purge orchestration concurrency runtime failed (intent=%s)",
                intent_type,
                exc_info=True,
            )
        try:
            await cleanup_orchestration_pool(intent_type)
        except Exception:  # noqa: BLE001 - 池回收失败不影响删除
            logger.warning(
                "purge orchestration workspace pool failed (intent=%s)",
                intent_type,
                exc_info=True,
            )

    async def member_index(self) -> dict[str, list[str]]:
        """被编排引用的智能体 → 引用它的编排 intent_type 列表。"""
        intents = await self._raw_intents()
        mappings = await self._mappings()
        index: dict[str, list[str]] = {}
        for item in intents:
            if not self.is_orchestration(item):
                continue
            intent_type = str(item.get("intent_type") or "")
            codes = [
                str(code)
                for code in (item.get("sub_agent_names") or [])
                if str(code or "").strip()
            ]
            main = str((mappings.get(intent_type) or {}).get("agent") or "").strip()
            if main and main not in codes:
                codes.append(main)
            for code in codes:
                index.setdefault(code, [])
                if intent_type and intent_type not in index[code]:
                    index[code].append(intent_type)
        return index

    async def find_agent_references(self, agent_code: str) -> list[dict[str, Any]]:
        code = normalize_agent_code(agent_code)
        index = await self.member_index()
        referenced = index.get(code) or []
        if not referenced:
            return []
        intents = await self._raw_intents()
        by_code = {
            str(item.get("intent_type") or ""): str(
                item.get("intent_name") or ""
            )
            for item in intents
        }
        return [
            {"intent_type": intent_type, "name": by_code.get(intent_type, intent_type)}
            for intent_type in referenced
        ]


def _service() -> OrchestrationService:
    return OrchestrationService(_client())


def _detail_or_raise(exc: Exception) -> HTTPException:
    if isinstance(exc, OrchestrationError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    if isinstance(exc, ManageClientError):
        status = exc.status_code if exc.status_code in (400, 404, 409) else 502
        return HTTPException(status_code=status, detail=_manage_detail(exc.detail))
    return HTTPException(status_code=500, detail=str(exc))


@router.get("/patterns")
async def list_patterns() -> dict[str, Any]:
    return {"items": [dict(item) for item in PATTERN_METADATA]}


@router.get("")
async def list_orchestrations(
    request: Request, keyword: str | None = None
) -> dict[str, Any]:
    operator, all_access = await request_scope(request)
    owner = None if all_access else operator
    try:
        result = await _service().list_orchestrations(keyword=keyword, owner=owner)
    except (OrchestrationError, ManageClientError) as exc:
        raise _detail_or_raise(exc) from exc
    from .market import attach_orchestration_publish_state

    await attach_orchestration_publish_state(result.get("items") or [])
    return result


@router.get("/{intent_type}")
async def get_orchestration(
    intent_type: str, request: Request
) -> dict[str, Any]:
    operator, all_access = await request_scope(request)
    try:
        result = await _service().get_orchestration(
            intent_type, operator=operator, include_all=all_access
        )
    except (OrchestrationError, ManageClientError) as exc:
        raise _detail_or_raise(exc) from exc
    from .market import attach_orchestration_publish_state

    await attach_orchestration_publish_state([result])
    return result


@router.post("", status_code=201)
async def create_orchestration(
    payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    operator, all_access = await request_scope(request)
    try:
        return await _service().create_orchestration(
            payload, operator=operator, include_all=all_access
        )
    except (OrchestrationError, ManageClientError) as exc:
        raise _detail_or_raise(exc) from exc


@router.put("/{intent_type}")
async def update_orchestration(
    intent_type: str, payload: dict[str, Any], request: Request
) -> dict[str, Any]:
    operator, all_access = await request_scope(request)
    try:
        return await _service().update_orchestration(
            intent_type,
            payload,
            operator=operator,
            include_all=all_access,
        )
    except (OrchestrationError, ManageClientError) as exc:
        raise _detail_or_raise(exc) from exc


@router.delete("/{intent_type}", status_code=204)
async def delete_orchestration(
    intent_type: str, request: Request
) -> None:
    operator, all_access = await request_scope(request)
    try:
        await _service().delete_orchestration(
            intent_type, operator=operator, include_all=all_access
        )
    except (OrchestrationError, ManageClientError) as exc:
        raise _detail_or_raise(exc) from exc
    from .market import purge_orchestration_records

    await purge_orchestration_records(intent_type)
