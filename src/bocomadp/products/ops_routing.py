"""排障助手前置路由：在新建会话前判断用户问题是否属于排障类问题。

方案 B：不在已有业务会话里按消息内容改写运行目标，而是由本路由在新建会话前
给出建议目标（命中时为 ``_ops-assistant``，否则为空）；前端据此显式创建会话，
使 ``session_targets``、场景码、池归属与权限校验都按最终显式目标正确计算。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..ids import OPS_ASSISTANT_CODE
from .identity import platform_router

router: APIRouter = platform_router(
    prefix="/api/assistant", tags=["platform-assistant"]
)

# 强排障短语：直接判定命中（不依赖主题词组合）
_STRONG_PHRASES: tuple[str, ...] = (
    "智能体超时",
    "智能体回复失败",
    "智能体一直转圈",
    "智能体无响应",
    "智能体没反应",
    "智能体无法使用",
    "智能体用不了",
    "智能体报错",
    "智能体卡住",
    "智能体失败",
    "回复失败",
    "模型调用失败",
    "调用模型失败",
    "并发上限",
    "并发限制",
    "提示并发",
    "请求被拒绝",
    "被拒绝了",
    "工具调用失败",
    "工具失败",
    "知识库失败",
    "知识库检索失败",
    "检索失败",
    "loop超限",
    "loop 超限",
    "反复调用工具",
    "exceed_max_iters",
    "sceneapikeyerror",
    "busy_error",
    "throttled_error",
    "一直转圈",
    "一直没响应",
    "外部调用 403",
    "外部接口 403",
    "没反应",
    "用不了",
    "无法使用",
)

# 主题词 + 故障词：组合判定
_SUBJECT_WORDS: tuple[str, ...] = (
    "智能体",
    "助手",
    "平台",
    "会话",
    "回复",
    "调用",
    "并发",
    "工具",
    "知识库",
    "联网",
    "检索",
    "模型",
    "发布",
    "接口",
    "应用",
    "agent",
    "mcp",
)

_FAILURE_WORDS: tuple[str, ...] = (
    "超时",
    "转圈",
    "无响应",
    "没反应",
    "失败",
    "报错",
    "错误",
    "异常",
    "拒绝",
    "上限",
    "卡住",
    "掉线",
    "401",
    "403",
    "429",
    "500",
    "502",
    "503",
    "timeout",
    "timed out",
    "error",
    "failed",
)

# 创建/开发意图：避免“帮我创建一个处理超时的智能体”类需求误入排障
_CREATE_INTENT_WORDS: tuple[str, ...] = (
    "创建",
    "新建",
    "搭建",
    "生成一个",
    "写一个",
    "做一个",
    "开发",
    "帮我建",
    "制作",
    "配置一下",
)

# 明确排障意图：与创建意图同时出现时仍视为排障（如“创建后报错了”）
_EXPLICIT_TROUBLESHOOT_WORDS: tuple[str, ...] = (
    "排查",
    "为什么",
    "失败原因",
    "报错",
    "异常",
    "用不了",
    "无法使用",
    "没反应",
    "一直转圈",
    "超时了",
    "上限",
    "被拒绝",
    "连不上",
)

_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "concurrency-limit",
        ("并发", "上限", "拒绝", "busy_error", "throttled_error", "排队"),
    ),
    (
        "reply-failed",
        (
            "回复失败",
            "模型调用失败",
            "模型失败",
            "鉴权",
            "限流",
            "凭证",
            "apikey",
            "api key",
            "场景码",
            "401",
            "429",
            "sceneapikeyerror",
            "e-llm",
            "ellm",
        ),
    ),
    (
        "tool-failed",
        ("工具", "mcp", "连接器", "tool_call_failed"),
    ),
    (
        "knowledge-failed",
        ("知识库", "检索", "knowledge_search_failed", "faq"),
    ),
    (
        "config-publish",
        ("403", "未发布", "发布", "配置缺失", "无法进入市场"),
    ),
    (
        "loop-limit",
        ("loop", "循环", "exceed_max_iters", "反复调用"),
    ),
    (
        "agent-timeout",
        ("超时", "转圈", "无响应", "没反应", "卡住", "很慢", "延迟", "timeout"),
    ),
)


def _contains(text: str, words: tuple[str, ...]) -> list[str]:
    lowered = text.lower()
    return [word for word in words if word.lower() in lowered]


def classify_ops_query(text: str) -> dict[str, Any]:
    """按关键词规则判断问题是否属于排障类；纯确定性、无外部依赖。"""
    query = str(text or "").strip()
    if not query:
        return {
            "matched": False,
            "agent_code": "",
            "category": "",
            "matched_keywords": [],
            "reason": "问题为空",
        }
    matched_strong = _contains(query, _STRONG_PHRASES)
    matched_subject = _contains(query, _SUBJECT_WORDS)
    matched_failure = _contains(query, _FAILURE_WORDS)
    create_intent = bool(_contains(query, _CREATE_INTENT_WORDS))
    troubleshoot_intent = bool(
        _contains(query, _EXPLICIT_TROUBLESHOOT_WORDS)
    )

    matched = bool(matched_strong) or (
        bool(matched_subject) and bool(matched_failure)
    )
    # “创建一个处理超时的智能体”是创建需求，不应误路由为排障；
    # 同时出现明确排障意图（排查/报错/用不了等）时仍按排障处理。
    if create_intent and not troubleshoot_intent:
        matched = False

    keywords: list[str] = []
    for item in (*matched_strong, *matched_subject, *matched_failure):
        if item not in keywords:
            keywords.append(item)

    if not matched:
        return {
            "matched": False,
            "agent_code": "",
            "category": "",
            "matched_keywords": keywords[:8],
            "reason": "未命中排障类问题",
        }

    category = "agent-troubleshoot"
    for name, words in _CATEGORY_RULES:
        if _contains(query, words):
            category = name
            break
    return {
        "matched": True,
        "agent_code": OPS_ASSISTANT_CODE,
        "category": category,
        "matched_keywords": keywords[:8],
        "reason": "命中排障关键词，建议进入使用问题排障助手",
    }


class RouteQueryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)


@router.post("/route")
async def route_assistant(payload: RouteQueryRequest) -> dict[str, Any]:
    """新建会话前判定问题类型：命中返回 ``_ops-assistant``，由调用方显式建会话。"""
    return classify_ops_query(payload.query)


__all__ = ["classify_ops_query", "router"]
