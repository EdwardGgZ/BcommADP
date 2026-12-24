"""原平台跨知识搜索配置、引用空间与运行期工具适配。

与原平台保持同一链路：
- 智能体级配置存 ``platform_cross_search_configs``（自配空间 + 检索参数）；
- 引用空间存 ``platform_cross_search_refs``（按 ``owner_user_code`` 登记）；
- 运行期 ``cross_search`` 工具按 owner 分组多次调用知识服务平台并合并结果；
- 不使用 SDK ``KnowledgeAgentPolicy`` 的单 ``user_code`` 简化模型。
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any

import httpx
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..adapters.bocomagent import get_session_context
from ..config import SdkAdapterSettings
from ..ids import normalize_agent_code
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError
from .enterprise_tools.config.cross_search_config import (
    CrossSearchConfig,
    get_cross_search_config,
)
from .enterprise_tools.config.knowledge_space_config import (
    get_knowledge_space_config,
)
from .identity import current_user, platform_router
from .ownership import OwnershipError, agent_owner, require_agent_owner
from .store import get_product_repository, new_id, now_iso

logger = logging.getLogger("bocomadp.cross_search")

CONFIGS = "cross_search_configs"
REFS = "cross_search_refs"
TOOL_NAME = "cross_search"
TOOL_DISPLAY_NAME = "混合搜索"

router = platform_router(prefix="/api/agents", tags=["platform-cross-search"])

#: 跨知识搜索工具参数 schema（模型只传完整查询语句）
CROSS_SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "keyword": {
            "type": "string",
            "description": "用户的完整查询语句，禁止提取关键词或修改用户输入",
        }
    },
    "required": ["keyword"],
}

_CONFIG_DEFAULTS: dict[str, Any] = {
    "user_code": "",
    "search_type": "0",
    "space_code_list": [],
    "team_space_code_list": [],
    "psnl_space_code_id": "",
    "psnl_category_id_list": [],
    "customized_tag_list": [],
    "text_top_n": None,
    "vector_top_n": None,
}


class CrossSearchConfigPayload(BaseModel):
    """智能体级跨知识搜索配置（字段与原平台保持一致）。"""

    model_config = ConfigDict(extra="forbid")

    user_code: str = ""
    search_type: str = "0"
    space_code_list: list[str] = Field(default_factory=list)
    team_space_code_list: list[str] = Field(default_factory=list)
    psnl_space_code_id: str = ""
    psnl_category_id_list: list[str] = Field(default_factory=list)
    customized_tag_list: list[str] = Field(default_factory=list)
    text_top_n: int | None = Field(default=None, ge=1)
    vector_top_n: int | None = Field(default=None, ge=1)

    @field_validator("search_type")
    @classmethod
    def _check_search_type(cls, value: str) -> str:
        text = str(value or "0").strip() or "0"
        if text not in ("0", "1", "2"):
            raise ValueError("search_type 仅支持 0/1/2")
        return text

    @field_validator(
        "space_code_list",
        "team_space_code_list",
        "psnl_category_id_list",
        "customized_tag_list",
        mode="before",
    )
    @classmethod
    def _coerce_list(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except (TypeError, ValueError):
                parsed = [value]
            value = parsed if isinstance(parsed, list) else [parsed]
        if not isinstance(value, (list, tuple)):
            raise ValueError("必须是字符串数组")
        return [str(item).strip() for item in value if str(item or "").strip()]


class RefSpaceCreate(BaseModel):
    """引用空间同步项（被引用空间的创建者 userCode + 空间 id）。"""

    model_config = ConfigDict(extra="forbid")

    owner_user_code: str = Field(min_length=1, max_length=64)
    space_code: str = Field(min_length=1, max_length=128)


def _manage_client() -> ManageClient:
    return ManageClient(SdkAdapterSettings.from_env())


def _agent_service() -> AgentService:
    return AgentService(_manage_client())


def _normalize_config_record(payload: Any) -> dict[str, Any]:
    raw = payload if isinstance(payload, dict) else {}
    result = dict(_CONFIG_DEFAULTS)
    result.update({key: raw.get(key, result[key]) for key in _CONFIG_DEFAULTS})
    return result


async def load_agent_config(agent_code: str) -> dict[str, Any] | None:
    """读取智能体跨知识搜索配置；无记录返回 None（运行期回退全局配置）。"""
    records = await get_product_repository().list(
        CONFIGS, filters={"agent_code": normalize_agent_code(agent_code)}
    )
    if not records:
        return None
    return _normalize_config_record(records[0].get("payload"))


async def load_agent_refs(agent_code: str) -> list[dict[str, Any]]:
    records = await get_product_repository().list(
        REFS, filters={"agent_code": normalize_agent_code(agent_code)}
    )
    return [
        {
            "owner_user_code": str(record.get("owner_user_code") or ""),
            "space_code": str(record.get("space_code") or ""),
            "space_name": str(record.get("space_name") or ""),
            "created_at": record.get("created_at", ""),
        }
        for record in records
    ]


async def save_agent_config(
    agent_code: str, owner: str, config: dict[str, Any]
) -> dict[str, Any]:
    code = normalize_agent_code(agent_code)
    repo = get_product_repository()
    records = await repo.list(CONFIGS, filters={"agent_code": code})
    payload = dict(config)
    if records:
        result = await repo.update(
            CONFIGS,
            records[0]["id"],
            {"user_id": owner, "agent_code": code, "payload": payload},
        )
        return result or {**records[0], **payload}
    timestamp = now_iso()
    record = {
        "id": new_id(),
        "user_id": owner,
        "agent_code": code,
        "payload": payload,
        "created_at": timestamp,
        "updated_at": timestamp,
    }
    await repo.insert(CONFIGS, record)
    return record


async def delete_agent_config(agent_code: str) -> bool:
    code = normalize_agent_code(agent_code)
    repo = get_product_repository()
    records = await repo.list(CONFIGS, filters={"agent_code": code})
    deleted = False
    for record in records:
        deleted = await repo.delete(CONFIGS, record["id"]) or deleted
    return deleted


async def sync_agent_refs(
    agent_code: str,
    owner: str,
    refs: list[dict[str, str]],
) -> list[dict[str, Any]]:
    code = normalize_agent_code(agent_code)
    repo = get_product_repository()
    existing = await repo.list(REFS, filters={"agent_code": code})
    for record in existing:
        await repo.delete(REFS, record["id"])
    timestamp = now_iso()
    items: list[dict[str, Any]] = []
    for item in refs:
        space_code = str(item.get("space_code") or "").strip()
        owner_user_code = str(item.get("owner_user_code") or "").strip()
        if not space_code or not owner_user_code:
            continue
        space_name = str(item.get("space_name") or space_code).strip()
        record = {
            "id": new_id(),
            "user_id": owner,
            "agent_code": code,
            "owner_user_code": owner_user_code,
            "space_code": space_code,
            "space_name": space_name,
            "payload": {},
            "created_at": timestamp,
            "updated_at": timestamp,
        }
        await repo.insert(REFS, record)
        items.append(
            {
                "owner_user_code": owner_user_code,
                "space_code": space_code,
                "space_name": space_name,
                "created_at": timestamp,
            }
        )
    return items


async def fetch_space_names(
    owner_user_code: str, timeout: float | None = None
) -> dict[str, str]:
    """调用知识空间目录网关查询某 owner 的企业知识空间名称。"""
    config = get_knowledge_space_config()
    if not config.api_url:
        raise ValueError("知识空间目录服务未配置")
    message = {
        "REQ_HEAD": {"TRAN_PROCESS": "", "TRAN_ID": ""},
        "REQ_BODY": {
            "param": {
                "userCode": owner_user_code,
                "pageNum": 1,
                "pageSize": 1000,
                "offSet": 0,
                "spaceCategory": 2,
            }
        },
    }
    headers = {
        "Accept": "*/*",
        "userCode": owner_user_code,
        "Jumpcloud-Env": os.getenv("JUMPCLOUD_ENV", "BASE"),
    }
    try:
        async with httpx.AsyncClient(
            timeout=timeout or config.timeout
        ) as client:
            response = await client.post(
                config.api_url,
                headers=headers,
                files={"REQ_MESSAGE": (None, json.dumps(message, ensure_ascii=False))},
            )
            response.raise_for_status()
            payload = response.json()
    except Exception:  # noqa: BLE001 - 查名失败由调用方回退 space_code
        logger.warning(
            "queryPageKnSpace failed (owner=%s)", owner_user_code, exc_info=True
        )
        return {}
    if str(payload.get("RSP_HEAD", {}).get("TRAN_SUCCESS") or "") != "1":
        return {}
    result = payload.get("RSP_BODY", {}).get("result") or {}
    rows = result.get("data") if isinstance(result, dict) else None
    names: dict[str, str] = {}
    for row in rows or []:
        info = row.get("spaceInfo") if isinstance(row, dict) else None
        if not isinstance(info, dict) or not info.get("spaceId"):
            continue
        names[str(info["spaceId"])] = str(info.get("spaceName") or "")
    return names


async def _ensure_cross_search_bound(agent_code: str) -> bool:
    """确保智能体绑定了平台 cross_search 本地工具（原平台自动放行等价逻辑）。"""
    code = normalize_agent_code(agent_code)
    service = _agent_service()
    try:
        profile = await service.get_profile(code)
    except (ManageClientError, AgentServiceError):
        return False
    local_tools = list((profile.get("agent") or {}).get("local_tools") or [])
    if TOOL_NAME in local_tools:
        return False
    local_tools.append(TOOL_NAME)
    await service.update_agent(code, {"local_tools": local_tools})
    return True


async def _record_version(agent_code: str) -> None:
    try:
        from ..versions.service import record_agent_version

        await record_agent_version(normalize_agent_code(agent_code))
    except Exception:  # noqa: BLE001 - 版本补记失败不阻断配置保存
        logger.warning("记录智能体版本失败 agent=%s", agent_code, exc_info=True)


async def _require_agent(
    agent_code: str, request: Request
) -> tuple[str, str]:
    operator = current_user(request)
    try:
        agent = await require_agent_owner(
            _agent_service(), agent_code, operator
        )
    except OwnershipError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except (ManageClientError, AgentServiceError) as exc:
        detail = getattr(exc, "detail", str(exc))
        raise HTTPException(status_code=502, detail=detail) from exc
    owner = agent_owner(agent) or operator
    return operator, owner


@router.get("/{agent_code}/cross-search-config")
async def get_agent_cross_search_config(
    agent_code: str, request: Request
) -> dict[str, Any]:
    _, _ = await _require_agent(agent_code, request)
    code = normalize_agent_code(agent_code)
    config = await load_agent_config(code)
    if config is None:
        return {"agent_code": code, "configured": False, "config": None}
    return {"agent_code": code, "configured": True, "config": config}


@router.put("/{agent_code}/cross-search-config")
async def set_agent_cross_search_config(
    agent_code: str, body: CrossSearchConfigPayload, request: Request
) -> dict[str, Any]:
    _, owner = await _require_agent(agent_code, request)
    code = normalize_agent_code(agent_code)
    config = body.model_dump()
    await save_agent_config(code, owner, config)
    await _ensure_cross_search_bound(code)
    await _record_version(code)
    return {"agent_code": code, "configured": True, "config": config}


@router.delete("/{agent_code}/cross-search-config")
async def reset_agent_cross_search_config(
    agent_code: str, request: Request
) -> dict[str, Any]:
    await _require_agent(agent_code, request)
    code = normalize_agent_code(agent_code)
    deleted = await delete_agent_config(code)
    if deleted:
        await _record_version(code)
    return {"agent_code": code, "configured": False}


@router.get("/{agent_code}/cross-search-refs")
async def list_agent_cross_search_refs(
    agent_code: str, request: Request
) -> dict[str, Any]:
    await _require_agent(agent_code, request)
    code = normalize_agent_code(agent_code)
    items = await load_agent_refs(code)
    return {"agent_code": code, "items": items}


@router.put("/{agent_code}/cross-search-refs")
async def set_agent_cross_search_refs(
    agent_code: str, body: list[RefSpaceCreate], request: Request
) -> dict[str, Any]:
    _, owner = await _require_agent(agent_code, request)
    code = normalize_agent_code(agent_code)
    names: dict[tuple[str, str], str] = {}
    for owner_user_code in {item.owner_user_code for item in body}:
        space_names = await fetch_space_names(owner_user_code)
        for item in body:
            if item.owner_user_code != owner_user_code:
                continue
            names[(owner_user_code, item.space_code)] = (
                space_names.get(item.space_code) or item.space_code
            )
    refs = [
        {
            "owner_user_code": item.owner_user_code,
            "space_code": item.space_code,
            "space_name": names[(item.owner_user_code, item.space_code)],
        }
        for item in body
    ]
    items = await sync_agent_refs(code, owner, refs)
    await _ensure_cross_search_bound(code)
    await _record_version(code)
    return {"agent_code": code, "items": items}


# ---------------------------------------------------------------------------
# 运行期 cross_search 工具（移植原平台按 owner 分组调用与结果归一化）
# ---------------------------------------------------------------------------


def _build_req_message(
    keyword: str,
    config: CrossSearchConfig,
    *,
    agent_config: dict[str, Any] | None = None,
    user_code: str | None = None,
    space_code_list: list[str] | None = None,
) -> str:
    agent_config = agent_config or {}
    effective_user_code = (
        str(agent_config.get("user_code") or "") or config.user_code
    )
    effective_search_type = (
        str(agent_config.get("search_type") or "") or config.search_type
    )
    agent_spaces = agent_config.get("space_code_list") or []
    effective_space_codes = list(agent_spaces) if agent_spaces else list(
        config.space_code_list
    )
    agent_tags = agent_config.get("customized_tag_list") or []
    effective_tags = list(agent_tags) if agent_tags else list(
        config.customized_tag_list
    )
    text_top_n = agent_config.get("text_top_n")
    vector_top_n = agent_config.get("vector_top_n")
    effective_text_top_n = (
        text_top_n if text_top_n is not None else config.text_top_n
    )
    effective_vector_top_n = (
        vector_top_n if vector_top_n is not None else config.vector_top_n
    )
    if user_code is not None:
        effective_user_code = user_code
    if space_code_list is not None:
        effective_space_codes = list(space_code_list)
    if not effective_user_code:
        raise ValueError(
            "userCode is required. 请在智能体配置接口或 cross_search 全局配置中设置。"
        )
    param: dict[str, Any] = {
        "keyword": keyword,
        "userCode": effective_user_code,
        "userRole": config.user_role,
        "searchType": effective_search_type,
        "textTopN": effective_text_top_n,
        "vectorTopN": effective_vector_top_n,
        "attachFlag": config.attach_flag,
        "caller": config.caller,
        "rerankFlag": config.rerank_flag,
        "reWriteFlag": config.rewrite_flag,
        "rerankTopN": config.rerank_top_n,
        "rerankRuleCode": config.rerank_rule_code,
        "qaType": config.qa_type,
        "vectorMinScore": (
            config.vector_min_score
            if config.vector_min_score is not None
            else 0
        ),
    }
    if effective_space_codes:
        param["spaceCodeList"] = effective_space_codes
    if effective_tags:
        param["customizedTagList"] = effective_tags
    if config.source_org_id_list:
        param["sourceOrgIdList"] = config.source_org_id_list
    if config.source_system_list:
        param["sourceSystemList"] = config.source_system_list
    if config.text_min_score is not None:
        param["textMinScore"] = config.text_min_score
    if config.pub_time_start:
        param["pubTimeStart"] = config.pub_time_start
    if config.pub_time_end:
        param["pubTimeEnd"] = config.pub_time_end
    req_message = {
        "REQ_HEAD": {
            "TRANS_PROCESS": "searchKnowledgeStandard",
            "TRAN_ID": "",
        },
        "REQ_BODY": {"param": param},
    }
    return json.dumps(req_message, ensure_ascii=False)


def _extract_entry_info(
    entry: dict[str, Any], source_type: str
) -> dict[str, Any]:
    content = str(entry.get("content") or "")
    score_raw = entry.get("score")
    file_name = str(entry.get("fileName") or "")
    para_title = str(entry.get("paraTitle") or "")
    file_id = str(entry.get("fileId") or "")
    para_id = str(entry.get("paraId") or "")
    try:
        score = float(score_raw) if score_raw not in (None, "") else None
    except (TypeError, ValueError):
        score = None
    result: dict[str, Any] = {
        "sourceType": source_type,
        "content": content,
        "score": score,
        "title": para_title or file_name or "无标题",
        "fileName": file_name,
        "fileId": file_id,
        "paraId": para_id,
        "pubTime": str(entry.get("pubTime") or ""),
        "createTime": str(entry.get("createTime") or ""),
        "updateTime": str(entry.get("updateTime") or ""),
        "knType": str(entry.get("knType") or ""),
        "customizedTags": entry.get("customizedTags") or [],
        "sceneCodes": entry.get("sceneCodes") or [],
        "sourceOrgId": str(entry.get("sourceOrgId") or ""),
        "validTimeStart": str(entry.get("validTimeStart") or ""),
        "validTimeEnd": str(entry.get("validTimeEnd") or ""),
        "taskId": str(entry.get("taskId") or ""),
        "mainTaskId": entry.get("mainTaskId") or [],
        "fromAttachment": entry.get("fromAttachment", False),
        "domainTags": entry.get("domainTags") or [],
    }
    for key in ("sorted", "page"):
        if entry.get(key) is not None:
            result[key] = entry[key]
    rerank_score_raw = entry.get("rerankScore")
    if rerank_score_raw is not None:
        try:
            result["rerankScore"] = float(rerank_score_raw)
        except (TypeError, ValueError):
            pass
    return result


def _extract_results(
    payload: dict[str, Any], keyword: str
) -> list[dict[str, Any]]:
    rsp_body = payload.get("RSP_BODY", payload)
    result_data = rsp_body.get("result", rsp_body) if isinstance(rsp_body, dict) else {}
    if not isinstance(result_data, dict):
        result_data = {}
    all_results: list[dict[str, Any]] = []
    for group, source in (
        ("textGroupList", "text"),
        ("vectorGroupList", "vector"),
        ("rerankGroupList", "rerank"),
    ):
        entries = result_data.get(group) or []
        if isinstance(entries, list):
            all_results.extend(
                _extract_entry_info(entry, source)
                for entry in entries
                if isinstance(entry, dict)
            )
    if not all_results:
        return [{"info": f"未找到相关内容。关键词: {keyword}"}]

    def _sort_key(row: dict[str, Any]) -> float:
        if "rerankScore" in row:
            return float(row["rerankScore"])
        return float(row.get("score") or 0.0)

    all_results.sort(key=_sort_key, reverse=True)
    return all_results


async def _post_gateway(
    config: CrossSearchConfig, req_message: str, keyword: str
) -> list[dict[str, Any]]:
    headers = dict(config.headers)
    headers.pop("Content-Type", None)
    async with httpx.AsyncClient(timeout=config.timeout) as client:
        response = await client.post(
            config.api_url,
            headers=headers,
            files={"REQ_MESSAGE": (None, req_message)},
        )
        response.raise_for_status()
        payload = response.json()
    rsp_head = payload.get("RSP_HEAD", {}) if isinstance(payload, dict) else {}
    if rsp_head.get("TRAN_SUCCESS") != "1":
        detail = (
            payload.get("RSP_BODY", {}).get("error", "")
            if isinstance(payload, dict)
            else ""
        )
        raise ValueError(
            f"cross search failed (status={rsp_head.get('PROCESS_STATUS_CODE', '')}): {detail}"
        )
    return _extract_results(payload, keyword)


async def search_cross_backend(
    keyword: str,
    *,
    agent_code: str,
) -> str:
    """按原平台逻辑：自配空间 + 引用空间按 owner_user_code 分组调用并合并。"""
    config = get_cross_search_config()
    if not config.api_url:
        raise ValueError(
            "cross_search.api_url is required. 请在 tool_config.yaml 配置。"
        )
    if not config.caller:
        raise ValueError(
            "cross_search.caller is required. 请在 tool_config.yaml 配置。"
        )
    agent_config = await load_agent_config(agent_code)
    refs = await load_agent_refs(agent_code)

    groups: list[tuple[str, list[str]]] = []
    own_codes = (
        (agent_config.get("space_code_list") or [])
        if agent_config
        else list(config.space_code_list)
    )
    if not own_codes and agent_config:
        own_codes = list(config.space_code_list)
    own_user_code = (
        str((agent_config or {}).get("user_code") or "") or config.user_code
    )
    if own_codes:
        groups.append((own_user_code, list(own_codes)))
    by_owner: dict[str, list[str]] = {}
    for ref in refs:
        space_code = ref.get("space_code") or ""
        owner_user_code = ref.get("owner_user_code") or ""
        if space_code and owner_user_code:
            by_owner.setdefault(owner_user_code, []).append(space_code)
    for owner_user_code, codes in by_owner.items():
        groups.append((owner_user_code, codes))

    all_results: list[dict[str, Any]] = []
    for user_code, codes in groups:
        if not codes:
            continue
        req_message = _build_req_message(
            keyword,
            config,
            agent_config=agent_config,
            user_code=user_code,
            space_code_list=codes,
        )
        all_results.extend(await _post_gateway(config, req_message, keyword))
    if not all_results:
        return json.dumps(
            [{"info": f"未找到相关内容。关键词: {keyword}"}],
            ensure_ascii=False,
        )
    # 与旧平台一致：若任一路返回无结果 info，合并结果中只保留真正命中项。
    hits = [item for item in all_results if "content" in item]
    if not hits:
        return json.dumps(all_results, ensure_ascii=False)
    hits.sort(
        key=lambda row: float(
            row.get("rerankScore") if "rerankScore" in row else (row.get("score") or 0.0)
        ),
        reverse=True,
    )
    return json.dumps(hits, indent=2, ensure_ascii=False)


async def cross_search(keyword: str) -> str:
    """跨知识搜索：跨场景、团队、个人知识空间混合召回检索。

    当需要在多个知识空间中检索信息、或需要跨不同来源的知识进行综合查询时使用。

    Args:
        keyword: 用户的完整查询语句，禁止提取关键词或修改用户输入。
    """
    try:
        agent_code = get_session_context().request_agent_code()
        if not agent_code:
            return json.dumps(
                [{"error": "缺少当前智能体上下文，无法读取跨知识搜索配置"}],
                ensure_ascii=False,
            )
        return await search_cross_backend(keyword, agent_code=agent_code)
    except httpx.TimeoutException:
        logger.error("Cross search request timed out.", exc_info=True)
        return json.dumps(
            [{"error": "跨知识搜索请求超时。"}], ensure_ascii=False
        )
    except httpx.HTTPError as exc:
        logger.error("Cross search request failed: %s", exc, exc_info=True)
        return json.dumps(
            [{"error": f"跨知识搜索请求失败: {exc}"}], ensure_ascii=False
        )
    except ValueError as exc:
        return json.dumps([{"error": f"{exc}"}], ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001 - 工具 fail-open 返回错误 JSON
        logger.error("Unexpected cross search error: %s", exc, exc_info=True)
        return json.dumps(
            [{"error": f"跨知识搜索失败: {exc}"}], ensure_ascii=False
        )


__all__ = [
    "CROSS_SEARCH_SCHEMA",
    "CrossSearchConfigPayload",
    "RefSpaceCreate",
    "TOOL_DISPLAY_NAME",
    "TOOL_NAME",
    "cross_search",
    "router",
    "search_cross_backend",
]
