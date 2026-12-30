"""平台内置排障助手的只读诊断工具。

供 ``_ops-assistant`` 在会话中调用：查询智能体配置、告警与指标、
并发/池运行态、会话错误摘要与排障手册。全部工具只读，不修改任何配置。

权限：所有已登录用户可用。工具从运行期会话上下文识别操作人，并按角色裁剪数据：
审核员/管理员（``is_reviewer``，admin 隐含）可查看全局数据；普通用户只能查看
本人创建或已发布市场的智能体，平台全局告警/并发/槽位明细不返回给普通用户。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from ..adapters.bocomagent import get_session_context
from ..config import SdkAdapterSettings
from ..ids import OPS_ASSISTANT_CODE, normalize_agent_code
from ..sdk.manage_client import ManageClient, ManageClientError
from ..services.agent_service import AgentService, AgentServiceError

_TRUNCATE = 400
_CONTENT_EXCERPT = 300
_ERROR_EXCERPT = 300

# 诊断文本来自配置片段、错误原文与会话消息，统一在 _clip 出口脱敏后再进入模型上下文。
_REDACTED = "[REDACTED]"
_SECRET_JSON_KEY = re.compile(
    r'(\\?"(?:[^"\\]*(?:api[_-]?key|secret|password|passwd|token|credential|'
    r'authorization|agent-key|guwp[-_]?token|private[-_]?key)[^"\\]*)\\?"\s*:\s*\\?")'
    r'[^"\\]*(\\?")',
    re.IGNORECASE,
)
_SECRET_BEARER = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_SECRET_QUERY = re.compile(
    r"([?&](?:key|apikey|api[_-]?key|token|access[_-]?token|password|secret)=)[^&\s\"'\\]+",
    re.IGNORECASE,
)


def _redact(text: str) -> str:
    """遮蔽常见凭证形态（JSON 密钥字段、Bearer 令牌、URL 查询参数）。"""
    text = _SECRET_JSON_KEY.sub(r"\1" + _REDACTED + r"\2", text)
    text = _SECRET_BEARER.sub(r"\1" + _REDACTED, text)
    return _SECRET_QUERY.sub(r"\1" + _REDACTED, text)

_FAILED_STATES = frozenset({"error", "failed", "denied", "interrupted"})
_ERROR_KEYWORDS = (
    "timeout",
    "timed out",
    "超时",
    "sceneapikeyerror",
    "e-llm",
    "ellm",
    "模型调用失败",
    "tool_call_failed",
    "exceed_max_iters",
    "失败",
    "异常",
    "error",
)


# ── 基础工具函数 ────────────────────────────────────────────────


def _client() -> ManageClient:
    return ManageClient(SdkAdapterSettings.from_env())


def _operator() -> str:
    ctx = get_session_context()
    # 有效 guwpToken 主体优先；?User= 管理直连入口由专用参数传递，
    # 与入口守卫 require_authenticated 口径一致。
    return ctx.user_id() or str(ctx.params().get("adp_direct_user") or "").strip()


def _context_params() -> dict[str, str]:
    return dict(get_session_context().params() or {})


def _detail(exc: Exception) -> str:
    return str(getattr(exc, "detail", None) or exc)


def _ok(**data: Any) -> str:
    return _redact(json.dumps({"success": True, **data}, ensure_ascii=False))


def _err(message: str, **extra: Any) -> str:
    return _redact(
        json.dumps({"success": False, "error": message, **extra}, ensure_ascii=False)
    )


def _clip(value: Any, limit: int = _TRUNCATE) -> Any:
    """递归脱敏并裁剪超长文本/集合，避免工具结果过大或泄露凭证。"""
    if isinstance(value, str):
        text = _redact(value)
        if len(text) <= limit:
            return text
        return text[:limit] + f"…(共{len(text)}字)"
    if isinstance(value, list):
        return [_clip(item, limit) for item in value[:50]]
    if isinstance(value, dict):
        return {key: _clip(item, limit) for key, item in value.items()}
    return value


def _clip_json(value: Any, limit: int = _ERROR_EXCERPT) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return _clip(value, limit)
    try:
        return _clip(json.dumps(value, ensure_ascii=False), limit)
    except (TypeError, ValueError):
        return _clip(str(value), limit)


async def _access() -> tuple[str, bool, str]:
    """返回 ``(operator, is_operator, error)``。

    所有已登录用户均可使用排障工具；是否具备全局视角由 ``is_operator`` 区分。
    角色查询异常时按最小权限（普通用户）处理，避免越权。
    """
    operator = _operator()
    if not operator:
        return "", False, "无法识别当前用户身份，请通过网关令牌登录后再试"
    from .identity import is_reviewer

    try:
        is_operator = bool(await is_reviewer(operator))
    except Exception:  # noqa: BLE001 - 角色查询异常按普通用户最小权限处理
        is_operator = False
    return operator, is_operator, ""


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _parse_dt(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


async def _published_codes(*, limit: int = 200) -> set[str]:
    """市场已发布（且配置未漂移）的智能体 code 集合，供普通用户可见范围使用。"""
    try:
        from .market import list_market

        result = await list_market(status=None, limit=limit)
    except Exception:  # noqa: BLE001 - 可见性读取失败按最小可见集处理
        return set()
    codes: set[str] = set()
    for item in result.get("items") or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("agent_code") or "").strip()
        if code and await _is_published(code):
            codes.add(code)
    return codes


async def _can_view_agent(code: str, operator: str) -> bool:
    """普通用户是否可查看/排查该智能体：本人创建或已发布市场。"""
    service = AgentService(_client())
    try:
        agent = await service.get_agent(code)
    except Exception:  # noqa: BLE001 - 读取失败按不可见处理
        return False
    created_by = str(agent.get("created_by") or "").strip()
    if created_by and created_by == operator:
        return True
    return await _is_published(code)


async def _visible_codes(operator: str) -> set[str]:
    """普通用户可见智能体集合：本人创建 + 市场已发布。"""
    codes: set[str] = set()
    try:
        mine = await AgentService(_client()).list_agents(
            limit=1000, owner=operator
        )
        for item in mine.get("items") or []:
            if not isinstance(item, dict):
                continue
            code = str(item.get("agent_code") or "").strip()
            if code:
                codes.add(code)
    except Exception:  # noqa: BLE001 - 本人列表失败不阻断已发布可见集
        pass
    codes.update(await _published_codes())
    return codes


# ── 1. 智能体列表 ──────────────────────────────────────────────

LIST_AGENTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "keyword": {
            "type": "string",
            "description": "按智能体名称/描述关键词过滤，可选",
        },
        "limit": {
            "type": "integer",
            "description": "返回数量上限，默认 50，最大 200",
        },
    },
}


async def list_agents(keyword: str = "", limit: int = 50) -> str:
    """列出当前用户可见的智能体，用于确认用户提到的目标智能体 agent_code。"""
    operator, is_operator, error = await _access()
    if error:
        return _err(error)
    try:
        size = max(1, min(int(limit or 50), 200))
    except (TypeError, ValueError):
        size = 50
    keyword_clean = str(keyword or "").strip() or None
    try:
        service = AgentService(_client())
        if is_operator:
            result = await service.list_agents(
                keyword=keyword_clean, limit=size
            )
            raw_items = [
                item
                for item in result.get("items") or []
                if isinstance(item, dict)
            ]
            total = result.get("total", len(raw_items))
        else:
            result = await service.list_agents(
                keyword=keyword_clean, limit=1000
            )
            published = await _published_codes()
            visible = [
                item
                for item in result.get("items") or []
                if isinstance(item, dict)
                and (
                    str(item.get("created_by") or "").strip() == operator
                    or str(item.get("agent_code") or "").strip() in published
                )
            ]
            total = len(visible)
            raw_items = visible[:size]
    except Exception as exc:  # noqa: BLE001 - 工具层返回可读错误给模型
        return _err(f"查询智能体列表失败：{_detail(exc)}")
    fields = (
        "agent_code",
        "name",
        "description",
        "status",
        "model_name",
        "created_by",
    )
    items = [
        {key: _clip(item.get(key), 200) for key in fields}
        for item in raw_items
    ]
    return _ok(
        total=total,
        items=items,
        scope="all" if is_operator else "visible",
    )


# ── 2. 智能体配置 ──────────────────────────────────────────────

GET_PROFILE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "agent_code": {
            "type": "string",
            "description": "目标智能体 agent_code",
        },
    },
    "required": ["agent_code"],
}


async def _is_published(code: str) -> bool:
    try:
        from .market import is_agent_published

        return bool(await is_agent_published(code))
    except Exception:  # noqa: BLE001 - 发布态读取失败不阻断排障
        return False


async def _agent_concurrency(code: str) -> dict[str, Any]:
    try:
        from ..adapters.bocomagent.concurrency import concurrency_config

        return _clip(
            await concurrency_config.get_concurrency(code, target_type="agent"),
            200,
        )
    except Exception as exc:  # noqa: BLE001 - 单项读取失败返回局部错误
        return {"error": _detail(exc)}


def _config_warnings(
    *,
    agent: dict[str, Any],
    skills: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    published: bool,
) -> list[str]:
    warnings: list[str] = []
    model_name = str(agent.get("model_name") or "").strip()
    if not model_name:
        warnings.append(
            "未显式配置模型名，运行期回退默认模型链；模型不可用或限流时可能超时/失败"
        )
    status = agent.get("status")
    if status is not None and str(status) != "1":
        warnings.append(f"智能体状态不是启用（status={status}）")
    local_tools = agent.get("local_tools") or []
    if not skills and not tools and not local_tools:
        warnings.append("未绑定任何技能、工具或本地工具")
    if not published:
        warnings.append(
            "当前未处于市场正式发布态：仅所有者/审核员可在调试窗口调用，"
            "外部接口调用返回 403"
        )
    return warnings


async def get_agent_profile(agent_code: str = "") -> str:
    """查看智能体配置、发布态与并发配置；不返回系统提示词全文与凭证。"""
    operator, is_operator, error = await _access()
    if error:
        return _err(error)
    code = str(agent_code or "").strip()
    if not code:
        return _err("agent_code 不能为空")
    try:
        code = normalize_agent_code(code)
    except Exception as exc:  # noqa: BLE001
        return _err(f"agent_code 不合法：{_detail(exc)}")
    service = AgentService(_client())
    if not is_operator:
        try:
            agent_info = await service.get_agent(code)
        except (ManageClientError, AgentServiceError) as exc:
            return _err(f"读取智能体配置失败：{_detail(exc)}")
        except Exception as exc:  # noqa: BLE001
            return _err(f"读取智能体配置失败：{_detail(exc)}")
        created_by = str(agent_info.get("created_by") or "").strip()
        owned = bool(created_by) and created_by == operator
        published = await _is_published(code)
        if not owned and not published:
            return _err("无权访问该智能体配置", agent_code=code)
        if not owned and published:
            return _ok(
                agent_code=code,
                name=agent_info.get("name")
                or agent_info.get("agent_name")
                or "",
                description=_clip(agent_info.get("description") or "", 300),
                status=agent_info.get("status"),
                model_name=agent_info.get("model_name") or "",
                published=True,
                scope="public_summary",
                concurrency=await _agent_concurrency(code),
                note=(
                    "该智能体由其他用户创建且已对外发布，仅返回公开摘要；"
                    "详细配置请参考市场说明或联系创建者"
                ),
            )
    try:
        profile = await service.get_profile(code)
    except (ManageClientError, AgentServiceError) as exc:
        return _err(f"读取智能体配置失败：{_detail(exc)}")
    except Exception as exc:  # noqa: BLE001 - 工具层返回可读错误给模型
        return _err(f"读取智能体配置失败：{_detail(exc)}")

    agent = profile.get("agent") if isinstance(profile.get("agent"), dict) else {}
    skills: list[dict[str, Any]] = []
    for item in profile.get("skills") or []:
        if isinstance(item, str):
            skills.append({"skill_code": item})
        elif isinstance(item, dict):
            skills.append(
                {
                    "skill_code": item.get("skill_code")
                    or item.get("skillCode")
                    or item.get("code")
                    or "",
                    "skill_name": item.get("skill_name")
                    or item.get("skillName")
                    or item.get("name")
                    or "",
                    "description": _clip(item.get("description") or "", 200),
                }
            )
    tools: list[dict[str, Any]] = []
    for item in profile.get("tools") or []:
        if isinstance(item, str):
            tools.append({"tool_code": item})
        elif isinstance(item, dict):
            tools.append(
                {
                    "tool_code": item.get("tool_code")
                    or item.get("toolCode")
                    or item.get("code")
                    or "",
                    "tool_name": item.get("tool_name")
                    or item.get("toolName")
                    or item.get("name")
                    or "",
                    "tool_filter": _clip(
                        item.get("tool_filter") or item.get("toolFilter"), 200
                    ),
                }
            )
    config = profile.get("config") if isinstance(profile.get("config"), dict) else {}
    published = await _is_published(code)
    system_prompt = str(agent.get("system_prompt") or "")
    return _ok(
        agent_code=code,
        name=agent.get("name") or agent.get("agent_name") or "",
        description=_clip(agent.get("description") or "", 300),
        status=agent.get("status"),
        model_name=agent.get("model_name") or "",
        scene_code=agent.get("scene_code") or "",
        local_tools=agent.get("local_tools") or [],
        config_json=_clip(agent.get("config_json"), 300),
        workspace=config.get("workspace"),
        memory=_clip(config.get("memory"), 300),
        context=_clip(config.get("context"), 300),
        knowledge=_clip(config.get("knowledge"), 300),
        system_prompt_chars=len(system_prompt),
        skills=skills,
        tools=tools,
        published=published,
        concurrency=await _agent_concurrency(code),
        config_warnings=_config_warnings(
            agent=agent, skills=skills, tools=tools, published=published
        ),
    )


# ── 3. 会话错误摘要 ────────────────────────────────────────────

SESSION_ERRORS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "agent_code": {
            "type": "string",
            "description": "按智能体筛选最近会话，可选",
        },
        "session_id": {
            "type": "string",
            "description": "指定会话 ID；提供时只检查该会话",
        },
        "limit": {
            "type": "integer",
            "description": "返回错误摘要条数上限，默认 20，最大 50",
        },
        "max_sessions": {
            "type": "integer",
            "description": "未指定会话时最多检查的最近会话数，默认 5，最大 10",
        },
    },
}


def _messages_of(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        items = raw.get("messages") or raw.get("items") or []
    elif isinstance(raw, list):
        items = raw
    else:
        items = []
    return [item for item in items if isinstance(item, dict)]


def _sessions_of(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        items = raw.get("sessions") or raw.get("items") or []
    elif isinstance(raw, list):
        items = raw
    else:
        items = []
    return [item for item in items if isinstance(item, dict)]


def _output_text(block: dict[str, Any]) -> str:
    output = block.get("output")
    if isinstance(output, str):
        return output
    if isinstance(output, list):
        parts: list[str] = []
        for item in output:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("value") or ""))
            elif item is not None:
                parts.append(str(item))
        return "\n".join(part for part in parts if part)
    if isinstance(output, dict):
        return _clip_json(output)
    return ""


def _looks_failed(text: str) -> bool:
    lowered = str(text or "").lower()
    return any(keyword in lowered for keyword in _ERROR_KEYWORDS)


def _summarize_messages(
    messages: list[dict[str, Any]], *, limit: int
) -> list[dict[str, Any]]:
    """提取助手的错误/空白回复/工具失败摘要；不返回完整对话内容。"""
    items: list[dict[str, Any]] = []
    for msg in messages:
        if str(msg.get("role") or "") != "assistant":
            continue
        finished_reason = msg.get("finished_reason") or msg.get("finishedReason")
        error_value = msg.get("error")
        content = msg.get("content")
        text_parts: list[str] = []
        tool_calls = 0
        tool_errors = 0
        tool_error_names: list[str] = []
        tool_names_by_id: dict[str, str] = {}
        empty = False
        if isinstance(content, str):
            if content.strip():
                text_parts.append(content)
            else:
                empty = True
        elif isinstance(content, list):
            if not content:
                empty = True
            for block in content:
                if not isinstance(block, dict):
                    if block:
                        text_parts.append(str(block))
                    continue
                block_type = str(block.get("type") or "")
                if block_type in ("text", "hint"):
                    text_parts.append(
                        str(block.get("text") or block.get("hint") or "")
                    )
                elif block_type == "tool_call":
                    tool_calls += 1
                    call_id = str(
                        block.get("id")
                        or block.get("toolCallId")
                        or block.get("tool_call_id")
                        or ""
                    )
                    if call_id:
                        tool_names_by_id[call_id] = str(
                            block.get("name") or block.get("tool_name") or ""
                        )
                elif block_type == "tool_result":
                    state = str(block.get("state") or "").lower()
                    output_text = _output_text(block)
                    if state in _FAILED_STATES or _looks_failed(output_text):
                        tool_errors += 1
                        result_id = str(
                            block.get("id")
                            or block.get("toolCallId")
                            or block.get("tool_call_id")
                            or ""
                        )
                        tool_error_names.append(
                            str(
                                block.get("name")
                                or block.get("tool_name")
                                or tool_names_by_id.get(result_id)
                                or result_id
                                or "?"
                            )
                        )
                        if output_text:
                            text_parts.append(output_text)
                elif isinstance(block.get("text"), str):
                    text_parts.append(block["text"])
        else:
            empty = not bool(content)

        text = "\n".join(part for part in text_parts if part)
        reason = str(finished_reason or "").lower()
        reason_suspicious = bool(reason) and reason not in (
            "completed",
            "finished",
            "stop",
            "end",
            "success",
        )
        suspicious = (
            bool(error_value)
            or reason_suspicious
            or tool_errors > 0
            or _looks_failed(text)
        )
        if not (suspicious or empty):
            continue
        item: dict[str, Any] = {
            "message_id": msg.get("id") or msg.get("messageId") or "",
            "time": msg.get("created_at")
            or msg.get("createdAt")
            or msg.get("finished_at")
            or msg.get("finishedAt"),
            "finished_reason": finished_reason,
            "error": _clip_json(error_value) if error_value else None,
            "empty_reply": empty,
            "tool_calls": tool_calls,
            "tool_errors": tool_errors,
            "tool_error_names": tool_error_names[:5],
        }
        if text:
            item["content_excerpt"] = text[:_CONTENT_EXCERPT]
        items.append(item)
        if len(items) >= limit:
            break
    return items


def _identity_headers() -> dict[str, str]:
    """构造透传给 SDK 的当前用户身份头（会话归属校验由 SDK 执行）。"""
    params = _context_params()
    headers: dict[str, str] = {}
    token = str(params.get("guwp_token") or "").strip()
    if token:
        headers["guwp-token"] = token
    user_id = _operator()
    if user_id:
        headers["usercode"] = user_id
        headers["X-User-ID"] = user_id
    login_name = str(params.get("login_name") or "").strip()
    if login_name:
        headers["loginname"] = login_name
    return headers


async def get_session_errors(
    agent_code: str = "",
    session_id: str = "",
    limit: int = 20,
    max_sessions: int = 5,
) -> str:
    """查看会话错误摘要；会话消息读取遵循 SDK 的会话归属校验。"""
    _, _, error = await _access()
    if error:
        return _err(error)
    try:
        size = max(1, min(int(limit or 20), 50))
    except (TypeError, ValueError):
        size = 20
    try:
        session_size = max(1, min(int(max_sessions or 5), 10))
    except (TypeError, ValueError):
        session_size = 5
    client = _client()
    headers = _identity_headers()
    sid = str(session_id or "").strip()
    if sid:
        try:
            raw = await client.list_session_messages(
                sid, limit=500, identity_headers=headers
            )
        except Exception as exc:  # noqa: BLE001 - 工具层返回可读错误给模型
            return _err(
                f"读取会话消息失败：{_detail(exc)}。"
                "会话消息仅允许会话所属用户读取；可改为排查智能体配置、告警与运行态。",
                session_id=sid,
            )
        messages = _messages_of(raw)
        errors = _summarize_messages(messages, limit=size)
        return _ok(
            session_id=sid,
            scanned_messages=len(messages),
            items=errors,
            note="错误摘要基于会话消息内容与结束原因做启发式提取，仅返回截断片段",
        )

    code = str(agent_code or "").strip()
    try:
        raw_sessions = await client.list_sdk_sessions_for_user(headers, limit=200)
    except Exception as exc:  # noqa: BLE001
        return _err(f"读取会话列表失败：{_detail(exc)}")
    sessions = _sessions_of(raw_sessions)
    candidates: list[dict[str, Any]] = []
    for item in sessions:
        item_agent = str(
            item.get("agentCode") or item.get("agent_code") or ""
        ).strip()
        if item_agent == OPS_ASSISTANT_CODE:
            continue
        if code and item_agent != code:
            continue
        candidates.append(item)
    candidates.sort(
        key=lambda item: str(
            item.get("updatedAt") or item.get("updated_at")
            or item.get("createdAt") or item.get("created_at") or ""
        ),
        reverse=True,
    )
    results: list[dict[str, Any]] = []
    skipped = 0
    for item in candidates[:session_size]:
        sid = str(item.get("id") or item.get("sessionId") or "").strip()
        if not sid:
            continue
        try:
            raw = await client.list_session_messages(
                sid, limit=300, identity_headers=headers
            )
        except Exception:  # noqa: BLE001 - 单个会话读取失败不影响其余
            skipped += 1
            continue
        errors = _summarize_messages(_messages_of(raw), limit=size - len(results))
        for entry in errors:
            entry = {
                **entry,
                "session_id": sid,
                "agent_code": item.get("agentCode") or item.get("agent_code") or "",
                "session_updated_at": item.get("updatedAt")
                or item.get("updated_at"),
            }
            results.append(entry)
            if len(results) >= size:
                break
        if len(results) >= size:
            break
    return _ok(
        agent_code=code,
        checked_sessions=min(len(candidates), session_size),
        skipped_sessions=skipped,
        items=results,
        note=(
            "仅检查当前用户最近会话；会话消息由 SDK 按归属校验，"
            "错误摘要为启发式提取，可能漏报或误报"
        ),
    )


# ── 4. 告警与指标 ──────────────────────────────────────────────

ALERTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "agent_code": {
            "type": "string",
            "description": "目标智能体 agent_code；不传则返回全部告警",
        },
        "hours": {
            "type": "integer",
            "description": "回溯小时数，默认 24，最大 168",
        },
        "limit": {
            "type": "integer",
            "description": "返回告警条数上限，默认 20，最大 50",
        },
    },
}

_ALERT_FIELDS = (
    "id",
    "rule_id",
    "rule_name",
    "metric",
    "scope",
    "agent_code",
    "agent_name",
    "severity",
    "status",
    "value",
    "threshold",
    "op",
    "message",
    "first_seen_at",
    "last_seen_at",
    "resolved_at",
    "detail",
)


async def get_agent_alerts(
    agent_code: str = "", hours: int = 24, limit: int = 20
) -> str:
    """查看近期告警与当前运行期指标，用于定位超时/并发拒绝/工具失败。"""
    operator, is_operator, error = await _access()
    if error:
        return _err(error)
    code = str(agent_code or "").strip()
    try:
        window = max(1, min(int(hours or 24), 168))
    except (TypeError, ValueError):
        window = 24
    try:
        size = max(1, min(int(limit or 20), 50))
    except (TypeError, ValueError):
        size = 20
    visible_codes: set[str] = set()
    if not is_operator:
        if code:
            if not await _can_view_agent(code, operator):
                return _err("无权查看该智能体告警", agent_code=code)
            visible_codes = {code}
        else:
            visible_codes = await _visible_codes(operator)
    from ..alerting import metrics as metrics_mod
    from ..alerting import store as store_mod

    try:
        history = await store_mod.list_history(limit=500, agent_code=code)
    except Exception as exc:  # noqa: BLE001 - 工具层返回可读错误给模型
        return _err(f"查询告警历史失败：{_detail(exc)}")
    cutoff = _now() - timedelta(hours=window)
    filtered: list[dict[str, Any]] = []
    for item in history.get("items") or []:
        if not isinstance(item, dict):
            continue
        if not is_operator and not code:
            item_agent = str(item.get("agent_code") or "").strip()
            if item_agent not in visible_codes:
                continue
        last_seen = _parse_dt(item.get("last_seen_at"))
        if last_seen is not None and last_seen < cutoff:
            continue
        filtered.append(
            _clip({key: item.get(key) for key in _ALERT_FIELDS}, _ERROR_EXCERPT)
        )
    matched = filtered[:size]

    def _sample_scope_matches(scope: str, target_code: str) -> bool:
        return (
            scope == target_code
            or scope.startswith(f"agent:{target_code}")
            or scope.startswith(f"{target_code}:")
        )

    metrics_summary: dict[str, Any]
    try:
        snapshot = await metrics_mod.collect()
        samples = [
            item for item in snapshot.get("samples") or [] if isinstance(item, dict)
        ]
        if is_operator and code:
            prefix_agent = f"agent:{code}"
            prefix_owner = f"{code}:"
            samples = [
                item
                for item in samples
                if str(item.get("scope") or "") == code
                or str(item.get("scope") or "").startswith(prefix_agent)
                or str(item.get("scope") or "").startswith(prefix_owner)
                or str(item.get("scope") or "") == "global"
            ]
        elif not is_operator:
            samples = [
                item
                for item in samples
                if any(
                    _sample_scope_matches(
                        str(item.get("scope") or ""), target
                    )
                    for target in visible_codes
                )
            ]
        metrics_summary = {
            "data_available": snapshot.get("data_available"),
            "window_minutes": snapshot.get("window_minutes"),
            "generated_at": snapshot.get("generated_at"),
            "samples": _clip(samples[:50], 200),
        }
    except Exception as exc:  # noqa: BLE001 - 指标采集失败不阻断告警查询
        metrics_summary = {"error": _detail(exc)}

    payload: dict[str, Any] = {
        "agent_code": code,
        "hours": window,
        "matched_total": len(filtered),
        "items": matched,
        "metrics": metrics_summary,
    }
    if not is_operator:
        payload["scope"] = "visible"
        payload["note"] = (
            "普通用户仅可查看本人创建或已发布智能体的告警与指标；"
            "平台全局指标不对普通用户展示"
        )
    return _ok(**payload)


# ── 5. 运行态 ──────────────────────────────────────────────────

RUNTIME_STATUS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "agent_code": {
            "type": "string",
            "description": "可选：附带该智能体的生效并发配置与槽位占用",
        },
    },
}


async def _user_runtime_status(code: str) -> str:
    """普通用户视角：仅返回目标智能体的并发配置与槽位占用摘要。"""
    result: dict[str, Any] = {
        "agent_code": code,
        "scope": "user_summary",
        "collected_at": _now().isoformat(timespec="seconds"),
    }
    try:
        from ..adapters.bocomagent.concurrency import concurrency_config

        try:
            result["concurrency"] = _clip(
                await concurrency_config.get_concurrency(
                    code, target_type="agent"
                ),
                200,
            )
        except Exception as exc:  # noqa: BLE001
            result["concurrency_error"] = _detail(exc)
        try:
            result["scene_containers"] = (
                await concurrency_config.scene_containers(code)
            )
        except Exception as exc:  # noqa: BLE001
            result["scene_containers_error"] = _detail(exc)
    except Exception as exc:  # noqa: BLE001
        result["concurrency_error"] = _detail(exc)

    try:
        from ..adapters.bocomagent.session_slot import (
            session_slot_workspace as slot_mod,
        )

        slots: dict[str, Any] = {
            "enabled": bool(slot_mod.slot_mode_enabled())
        }
        runtime = slot_mod.current_slot_runtime() if slots["enabled"] else None
        if runtime is not None:
            snapshot = await runtime.snapshot()
            agent_busy = 0
            for item in snapshot:
                if not isinstance(item, dict):
                    continue
                if (
                    str(item.get("state")) == "busy"
                    and str(item.get("owner") or "").strip() == code
                ):
                    agent_busy += 1
            slots["agent_busy"] = agent_busy
        result["slots"] = slots
    except Exception as exc:  # noqa: BLE001
        result["slots_error"] = _detail(exc)

    try:
        from ..alerting import signals

        result["platform_available"] = bool(await signals.redis_available())
    except Exception:  # noqa: BLE001
        result["platform_available"] = None
    return _ok(**result)


async def get_runtime_status(agent_code: str = "") -> str:
    """查看并发限额、调试池/业务池容器、槽位占用、Redis 与目标并发配置。"""
    operator, is_operator, error = await _access()
    if error:
        return _err(error)
    code = str(agent_code or "").strip()
    if not is_operator:
        if not code:
            return _err(
                "请指定要排查的智能体 agent_code；普通用户仅可查看本人创建或已发布的智能体"
            )
        if not await _can_view_agent(code, operator):
            return _err("无权查看该智能体运行状态", agent_code=code)
        return await _user_runtime_status(code)
    result: dict[str, Any] = {
        "success": True,
        "collected_at": _now().isoformat(timespec="seconds"),
    }
    try:
        from ..adapters.bocomagent.concurrency import concurrency_config

        result["max_containers"] = concurrency_config.max_containers()
        result["debug_containers"] = concurrency_config.debug_containers()
        result["per_user_sessions"] = concurrency_config.per_user_sessions()
        try:
            result["global_limits"] = _clip(
                await concurrency_config.get_global_limits(), 200
            )
        except Exception as exc:  # noqa: BLE001 - 单项读取失败返回局部错误
            result["global_limits_error"] = _detail(exc)
        if code:
            try:
                result["concurrency"] = _clip(
                    await concurrency_config.get_concurrency(
                        code, target_type="agent"
                    ),
                    200,
                )
            except Exception as exc:  # noqa: BLE001
                result["concurrency_error"] = _detail(exc)
            try:
                result["scene_containers"] = (
                    await concurrency_config.scene_containers(code)
                )
            except Exception as exc:  # noqa: BLE001
                result["scene_containers_error"] = _detail(exc)
    except Exception as exc:  # noqa: BLE001
        result["concurrency_error"] = _detail(exc)

    try:
        from ..alerting import signals

        result["redis_available"] = await signals.redis_available()
    except Exception as exc:  # noqa: BLE001
        result["redis_available"] = None
        result["redis_error"] = _detail(exc)

    try:
        from ..adapters.bocomagent.session_slot import (
            session_slot_workspace as slot_mod,
        )

        slots: dict[str, Any] = {
            "enabled": bool(slot_mod.slot_mode_enabled())
        }
        runtime = slot_mod.current_slot_runtime() if slots["enabled"] else None
        if runtime is not None:
            snapshot = await runtime.snapshot()
            total = len(snapshot)
            busy = 0
            by_owner: dict[str, int] = {}
            for item in snapshot:
                if not isinstance(item, dict):
                    continue
                if str(item.get("state")) != "busy":
                    continue
                busy += 1
                owner = str(item.get("owner") or "").strip() or "unknown"
                by_owner[owner] = by_owner.get(owner, 0) + 1
            slots.update(
                {
                    "total": total,
                    "busy": busy,
                    "idle": total - busy,
                    "busy_by_owner": dict(
                        sorted(
                            by_owner.items(),
                            key=lambda kv: kv[1],
                            reverse=True,
                        )[:20]
                    ),
                }
            )
            if code:
                slots["agent_busy"] = by_owner.get(code, 0)
        result["slots"] = slots
    except Exception as exc:  # noqa: BLE001
        result["slots_error"] = _detail(exc)

    return _redact(json.dumps(result, ensure_ascii=False))


# ── 6. 排障手册 ────────────────────────────────────────────────

RUNBOOK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "description": "问题关键词，如 超时、回复失败、并发、工具失败、发布",
        },
    },
}

RUNBOOK: tuple[dict[str, Any], ...] = (
    {
        "id": "agent-timeout",
        "title": "智能体超时 / 一直转圈",
        "symptoms": ["等待很久没有回复", "首 token 慢", "请求超时"],
        "checks": [
            "platform_ops_get_agent_alerts 查看 first_token_latency_ms 与并发水位/拒绝",
            "platform_ops_get_runtime_status 查看并发配额、槽位占用与 Redis 可用性",
            "platform_ops_get_session_errors 查看会话是否有空白回复或错误摘录",
            "platform_ops_get_agent_profile 检查模型名、场景码、工具绑定",
        ],
        "actions": [
            "等待或释放并发后重试；确认为并发打满时由审核员调整并发配置",
            "检查模型场景码/凭证是否有效，必要时切换可用模型",
            "移除慢工具或缩小 loop/知识库检索范围",
        ],
    },
    {
        "id": "reply-failed",
        "title": "回复失败 / 模型调用失败",
        "symptoms": ["回复失败", "模型调用失败", "鉴权/限流/上游错误"],
        "checks": [
            "platform_ops_get_agent_profile 检查 model_name、scene_code 与工具绑定",
            "platform_ops_get_agent_alerts 查看 tool_call_failed / knowledge_search_failed 与错误信息",
            "platform_ops_get_session_errors 查看失败回复的错误摘录",
        ],
        "actions": [
            "核对模型场景码与凭证是否有效、额度是否充足",
            "限流（429）时稍后重试；连接失败时检查模型网关网络",
        ],
    },
    {
        "id": "concurrency-limit",
        "title": "并发到达上限 / 被拒绝",
        "symptoms": ["提示并发上限", "busy_error", "throttled_error", "请求被拒绝"],
        "checks": [
            "platform_ops_get_runtime_status 查看并发限额、槽位 busy 与容器配额",
            "platform_ops_get_agent_alerts 查看 concurrency_throttled / concurrency_utilization",
            "platform_ops_get_agent_profile 查看该智能体并发配置",
        ],
        "actions": [
            "稍后重试，等待当前会话结束释放",
            "由审核员在运维管理调整并发配置或容器配额",
            "确认智能体已发布；未发布仅调试窗口可调用",
        ],
    },
    {
        "id": "tool-failed",
        "title": "工具调用失败",
        "symptoms": ["工具失败", "tool_call_failed", "MCP 调用异常"],
        "checks": [
            "platform_ops_get_agent_profile 检查 skills/tools/local_tools 绑定",
            "platform_ops_get_agent_alerts 查看 tool_call_failed 指标与告警",
            "platform_ops_get_session_errors 查看工具错误名称与摘录",
        ],
        "actions": [
            "检查工具是否启用、参数与凭证是否正确",
            "工具服务不可用时临时解除绑定后重试",
        ],
    },
    {
        "id": "knowledge-failed",
        "title": "知识库 / 联网检索失败",
        "symptoms": ["知识库失败", "检索失败", "knowledge_search_failed"],
        "checks": [
            "platform_ops_get_agent_alerts 查看 knowledge_search_failed 指标",
            "platform_ops_get_agent_profile 查看 knowledge 配置与 space_codes",
        ],
        "actions": [
            "检查知识空间配置、user_code 与检索服务可用性",
            "临时关闭知识库或缩小检索范围后重试",
        ],
    },
    {
        "id": "config-publish",
        "title": "智能体配置缺失 / 未发布",
        "symptoms": ["外部调用 403", "未发布", "无法进入市场", "配置缺失"],
        "checks": [
            "platform_ops_get_agent_profile 查看 status、published 与 config_warnings",
            "platform_ops_get_agent_alerts 查看该智能体告警",
        ],
        "actions": [
            "未发布时仅所有者/审核员可在调试窗口调用；外部接口需先完成审核发布",
            "补齐模型、工具与技能配置后重新验证",
        ],
    },
    {
        "id": "loop-limit",
        "title": "ReAct 循环达到最大次数",
        "symptoms": ["loop 超限", "exceed_max_iters", "反复调用工具"],
        "checks": [
            "platform_ops_get_agent_alerts 查看 loop_exceeded / loop_utilization",
            "platform_ops_get_session_errors 查看会话是否因 max_iters 结束",
        ],
        "actions": [
            "精简提示词或工具数量，缩小任务范围后重试",
            "检查工具是否反复返回失败导致循环",
        ],
    },
)


async def search_runbook(query: str = "") -> str:
    """检索内置排障手册，返回匹配条目与建议检查/动作。"""
    _, _, error = await _access()
    if error:
        return _err(error)
    text = str(query or "").strip().lower()
    matched: list[dict[str, Any]] = []
    if text:
        for entry in RUNBOOK:
            haystack = " ".join(
                [
                    entry["title"],
                    " ".join(entry["symptoms"]),
                    " ".join(entry["checks"]),
                    " ".join(entry["actions"]),
                ]
            ).lower()
            if text in haystack or any(
                keyword in haystack
                for keyword in text.replace("，", " ").replace(",", " ").split()
                if keyword
            ):
                matched.append(entry)
    items = matched[:3] if text else list(RUNBOOK[:7])
    return _ok(
        query=text,
        items=items,
        available_topics=[entry["title"] for entry in RUNBOOK],
    )


TOOL_SPECS: tuple[tuple[str, Any, str, dict[str, Any]], ...] = (
    (
        "platform_ops_list_agents",
        list_agents,
        "排障专用：列出当前用户可见的智能体（普通用户仅本人创建或已发布市场；"
        "审核员/管理员可看全量），可按关键词过滤，用于确认目标 agent_code；只读",
        LIST_AGENTS_SCHEMA,
    ),
    (
        "platform_ops_get_agent_profile",
        get_agent_profile,
        "排障专用：查看指定智能体的模型、场景码、工具/技能绑定、workspace、"
        "发布态与并发配置；普通用户仅可查看本人创建或已发布智能体的公开摘要；"
        "不返回系统提示词全文与凭证；只读",
        GET_PROFILE_SCHEMA,
    ),
    (
        "platform_ops_get_session_errors",
        get_session_errors,
        "排障专用：查看指定会话或当前用户最近会话的错误结束原因、空白回复、"
        "工具失败与错误摘录；会话归属由 SDK 校验；只读",
        SESSION_ERRORS_SCHEMA,
    ),
    (
        "platform_ops_get_agent_alerts",
        get_agent_alerts,
        "排障专用：查看近期告警与当前指标（首 token 延迟、并发水位/拒绝、"
        "loop 超限、工具/知识库失败）；普通用户仅返回本人/已发布智能体相关，"
        "审核员/管理员可看全局；只读",
        ALERTS_SCHEMA,
    ),
    (
        "platform_ops_get_runtime_status",
        get_runtime_status,
        "排障专用：查看并发限额、调试池/业务池容器配置、槽位占用、Redis 可用性"
        "与目标生效并发配置；普通用户需指定 agent_code 且仅返回本人/已发布智能体"
        "摘要，审核员/管理员可看全局；只读",
        RUNTIME_STATUS_SCHEMA,
    ),
    (
        "platform_ops_search_runbook",
        search_runbook,
        "排障专用：按问题关键词检索平台内置排障手册，返回检查项与建议动作",
        RUNBOOK_SCHEMA,
    ),
)

TOOL_NAMES: tuple[str, ...] = tuple(spec[0] for spec in TOOL_SPECS)

__all__ = ["RUNBOOK", "TOOL_NAMES", "TOOL_SPECS"]
