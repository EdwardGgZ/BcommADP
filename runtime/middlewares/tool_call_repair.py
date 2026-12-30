# -*- coding: utf-8 -*-
"""历史 tool_call 参数自愈中间件：发送前体检并修复坏 JSON。

模型输出被 ``max_tokens`` 截断或流式中断时，``ToolCallBlock.input`` 可能是
半截 JSON；框架执行工具时虽用 ``json_repair`` 兜底，却不回写 block，坏串会
永久留在 ``agent.state.context``，之后每轮原样重发导致上游网关解析失败、
会话卡死。本件通过 SDK 官方 ``on_model_call`` 钩子在请求发出前处置：

1. 空 / ``null`` / ``None`` → 规范化为 ``{}``；
2. 合法 dict → 原样不动（字节一致，护住 prompt cache）；
3. 半截 JSON 且 ``json_repair`` 产出非空 dict → 确定性序列化替换，并回写
   ``agent.state.context``（一次修好永久生效）；
4. 完全无法修复 → 成对剔除该 ``tool_call`` 与其 ``tool_result``（仅作用于
   本次发送副本），避免留下孤儿 ``role=tool`` 消息。

开关 ``ADP_TOOL_CALL_REPAIR``：未设置 / 空值 / ``1`` / ``true`` / ``yes`` /
``on`` 开启（默认）；``0`` / ``false`` / ``no`` / ``off`` 关闭。
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from agentscope.middleware import MiddlewareBase

logger = logging.getLogger("as")

MIDDLEWARE_NAME = "tool_call_repair"
ENABLED_ENV = "ADP_TOOL_CALL_REPAIR"

_EMPTY_LIKE = frozenset({"", "null", "None"})
_TRUTHY = frozenset({"1", "true", "yes", "on"})


def tool_call_repair_enabled() -> bool:
    raw = os.getenv(ENABLED_ENV, "").strip().lower()
    return not raw or raw in _TRUTHY


def repair_tool_call_input(raw: str | None) -> tuple[str | None, str]:
    """体检单个 ``tool_call.input``，返回 ``(修复后串 | None, verdict)``。

    verdict 取值：``ok`` / ``empty`` / ``repaired`` / ``unrepairable``。
    """
    text = raw or ""
    if text.strip() in _EMPTY_LIKE:
        return "{}", "empty"
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        return text, "ok"
    try:
        from json_repair import repair_json

        parsed = json.loads(repair_json(text, stream_stable=True))
    except Exception:  # noqa: BLE001 - 修复失败视为不可用
        return None, "unrepairable"
    if not isinstance(parsed, dict) or not parsed:
        return None, "unrepairable"
    return json.dumps(parsed, ensure_ascii=False), "repaired"


def drop_tool_call_pairs(messages: list[Any], ids: set[str]) -> list[Any]:
    """按 id 成对剔除 ``tool_call`` 与 ``tool_result``（返回副本）。"""
    if not ids:
        return messages
    out: list[Any] = []
    changed = False
    for msg in messages:
        blocks = getattr(msg, "content", None)
        if not isinstance(blocks, list):
            out.append(msg)
            continue
        kept = [
            block
            for block in blocks
            if not (
                getattr(block, "type", None) in ("tool_call", "tool_result")
                and getattr(block, "id", None) in ids
            )
        ]
        if len(kept) == len(blocks):
            out.append(msg)
            continue
        changed = True
        if kept:
            out.append(msg.model_copy(update={"content": kept}))
    return out if changed else messages


def sanitize_tool_calls(
    messages: list[Any],
) -> tuple[list[Any], dict[str, str], set[str], list[tuple[str, str, str, str]]]:
    """扫描消息列表，返回 ``(发送用消息, 修复表, 剔除 id, 处置明细)``。"""
    fixes: dict[str, str] = {}
    drop_ids: set[str] = set()
    actions: list[tuple[str, str, str, str]] = []
    out: list[Any] = []
    changed = False

    for msg in messages:
        blocks = getattr(msg, "content", None)
        if not isinstance(blocks, list):
            out.append(msg)
            continue
        new_blocks: list[Any] = []
        replaced = False
        for block in blocks:
            if getattr(block, "type", None) != "tool_call":
                new_blocks.append(block)
                continue
            raw = getattr(block, "input", "") or ""
            fixed, verdict = repair_tool_call_input(raw)
            if verdict == "ok":
                new_blocks.append(block)
                continue
            if verdict == "unrepairable":
                drop_ids.add(getattr(block, "id", ""))
                replaced = True
                actions.append(
                    ("unrepairable_dropped", getattr(block, "id", ""), getattr(block, "name", ""), raw)
                )
                continue
            assert fixed is not None
            new_blocks.append(block.model_copy(update={"input": fixed}))
            replaced = True
            fixes[getattr(block, "id", "")] = fixed
            actions.append((verdict, getattr(block, "id", ""), getattr(block, "name", ""), raw))
        if replaced:
            changed = True
            out.append(msg.model_copy(update={"content": new_blocks}))
        else:
            out.append(msg)

    if drop_ids:
        out = drop_tool_call_pairs(out, drop_ids)
        changed = True
    return (out if changed else messages), fixes, drop_ids, actions


class ToolCallRepairMiddleware(MiddlewareBase):
    """在 ``on_model_call`` 发送前修复/剔除不可用的工具调用参数。"""

    async def on_model_call(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Any,
    ) -> Any:
        if not tool_call_repair_enabled():
            return await next_handler(**input_kwargs)
        messages = input_kwargs.get("messages") or []
        try:
            new_messages, fixes, _, actions = sanitize_tool_calls(messages)
        except Exception as exc:  # noqa: BLE001 - 体检自身绝不阻断主流程
            logger.warning("[ToolCallRepair] inspect failed: %s", exc)
            return await next_handler(**input_kwargs)

        for verdict, call_id, tool_name, raw in actions:
            logger.warning(
                "[ToolCallRepair] %s tool=%s tool_call_id=%s raw_len=%d raw_head=%r",
                verdict,
                tool_name,
                call_id,
                len(raw),
                raw[:200],
            )
        if fixes:
            self._write_back(agent, fixes)
        if new_messages is not messages:
            input_kwargs["messages"] = new_messages
        return await next_handler(**input_kwargs)

    @staticmethod
    def _write_back(agent: Any, fixes: dict[str, str]) -> None:
        """把修复结果原地写回 ``agent.state.context``，一次修好永久生效。"""
        state = getattr(agent, "state", None)
        if state is None:
            return
        for msg in getattr(state, "context", None) or []:
            for block in getattr(msg, "content", None) or []:
                if (
                    getattr(block, "type", None) == "tool_call"
                    and getattr(block, "id", None) in fixes
                ):
                    block.input = fixes[block.id]


def build(ctx: Any, params: dict | None = None) -> ToolCallRepairMiddleware:
    """工厂：1.3.5 registry 只传 ctx，开关由 ADP_TOOL_CALL_REPAIR 控制。"""
    return ToolCallRepairMiddleware()
