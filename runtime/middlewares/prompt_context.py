# -*- coding: utf-8 -*-
"""提示词上下文中间件：平台公共提示词 + 请求级覆盖 + ``@skill:`` 标记。

通过 SDK 官方 ``on_system_prompt`` 扩展点装配（不改 whl）：

1. 请求 ``custom_params.custom_prompt`` 非空时整体覆盖框架提示词，并把
   ``<agent-skills>`` / ``<workspace>`` 运行时环境段补回末尾；
2. 否则按 ``agent_code`` → ``global`` 读取平台公共提示词（真源为
   ``platform_system_prompts``），支持 ``<用户提示词>`` / ``<技能注入>`` /
   ``<工作区>`` 占位符，未占位的框架段补在末尾；
3. 追加「本次请求指定技能」提示：用户消息中的 ``@skill:<name>`` 标记
   原样保留在上下文中，这里只把技能名告知模型，由模型按 ``<agent-skills>``
   中的指引读取对应 SKILL.md。

启用方式（零改 whl）：在 ``app_env`` 的 ``MIDDLEWARE_MODULES`` 中把
``middlewares.prompt_context`` 排在 ``middlewares.private_skills`` 之前，
以读取未经其它件改写的框架提示词（1.3.5 装配顺序即声明顺序）。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from agentscope.middleware import MiddlewareBase

logger = logging.getLogger("as")

MIDDLEWARE_NAME = "prompt_context"

_SECTIONS = ("agent-skills", "workspace")
_PLACEHOLDER_USER = "<用户提示词>"
_PLACEHOLDERS = {
    "agent-skills": "<技能注入>",
    "workspace": "<工作区>",
}
_MARKER_PREFIX = "@skill:"


def _extract_section(text: str, tag: str) -> str:
    """提取 ``<tag>...</tag>`` 整段（含标签），未命中返回空串。"""
    match = re.search(rf"<{tag}>.*?</{tag}>", text, re.DOTALL)
    return match.group(0) if match else ""


def _extract_base(text: str) -> str:
    """提取框架提示词中去掉运行时段后的基础部分。"""
    result = text
    for tag in _SECTIONS:
        section = _extract_section(result, tag)
        if section:
            result = result.replace(section, "")
    return result.strip("\n")


def _scan_skills(text: str) -> list[str]:
    """按出现顺序扫描 ``@skill:<name>`` 标记并去重（只读，不改正文）。

    关键字大小写不敏感；技能名到空白或 ``@`` 为止，且必须由空白或文本结尾
    收尾；``@skill:a@skill:b`` 这类无空白分隔的写法整段跳过。
    """
    lowered = text.lower()
    names: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        hit = lowered.find(_MARKER_PREFIX, index)
        if hit < 0:
            break
        start = hit + len(_MARKER_PREFIX)
        cursor = start
        while cursor < length and not text[cursor].isspace() and text[cursor] != "@":
            cursor += 1
        name = text[start:cursor]
        if name and (cursor >= length or text[cursor].isspace()):
            if name not in names:
                names.append(name)
            index = cursor
        else:
            cursor = start
            while cursor < length and not text[cursor].isspace():
                cursor += 1
            index = cursor
    return names


def _last_user_text(agent: Any) -> str:
    """取当前 Agent 上下文中最后一条用户消息的文本。"""
    context = getattr(getattr(agent, "state", None), "context", None) or []
    for msg in reversed(context):
        if getattr(msg, "role", "") != "user":
            continue
        parts = [
            str(getattr(block, "text", "") or "")
            for block in (getattr(msg, "content", None) or [])
            if getattr(block, "type", None) == "text"
        ]
        return "\n".join(parts)
    return ""


def _build_skill_note(agent: Any) -> str:
    skills = _scan_skills(_last_user_text(agent))
    if not skills:
        return ""
    return (
        "\n\n# 本次请求指定技能\n"
        f"用户指定优先使用以下技能：{'、'.join(skills)}。"
        "请先通过技能查看工具读取其 SKILL.md，再按其中的指令执行。"
    )


def compose_prompt(
    current_prompt: str,
    *,
    custom_prompt: str = "",
    platform_prompt: str = "",
    skill_note: str = "",
) -> str:
    """按请求覆盖 → 平台公共提示词 → 指定技能提示的顺序组装系统提示词。"""
    sections = {tag: _extract_section(current_prompt, tag) for tag in _SECTIONS}
    additions = [sections[tag] for tag in _SECTIONS if sections[tag]]

    if custom_prompt:
        result = custom_prompt.rstrip("\n")
        if additions:
            result += "\n\n" + "\n\n".join(additions)
        return result + skill_note

    if not platform_prompt:
        return current_prompt + skill_note

    result = platform_prompt
    base = _extract_base(current_prompt)
    if base:
        if _PLACEHOLDER_USER in result:
            result = result.replace(_PLACEHOLDER_USER, base)
        else:
            result = result.rstrip("\n") + "\n\n" + base
    for tag, placeholder in _PLACEHOLDERS.items():
        if sections[tag]:
            result = result.replace(placeholder, sections[tag])
    missing = [
        sections[tag]
        for tag in _SECTIONS
        if sections[tag] and _PLACEHOLDERS[tag] not in platform_prompt
    ]
    if missing:
        result = result + "\n\n" + "\n\n".join(missing)
    return result + skill_note


class PromptContextMiddleware(MiddlewareBase):
    """在 ``on_system_prompt`` 注入平台公共提示词与请求级提示词上下文。"""

    def __init__(self, ctx: Any, params: dict | None = None) -> None:
        self._agent_code = str(getattr(ctx, "agent_code", "") or "")

    async def on_system_prompt(self, agent: Any, current_prompt: str) -> str:
        from bocomadp.products.enterprise_tools.custom_params import get_custom_params

        custom = str(get_custom_params().get("custom_prompt") or "").strip()
        platform_prompt = ""
        if not custom:
            try:
                from bocomadp.products.system_prompts import get_prompt

                platform_prompt = await get_prompt(self._agent_code)
            except Exception as exc:  # noqa: BLE001 - 提示词读取失败不阻断对话
                logger.warning(
                    "[PromptContext] load prompt failed agent=%s: %s",
                    self._agent_code,
                    exc,
                )
        return compose_prompt(
            current_prompt,
            custom_prompt=custom,
            platform_prompt=platform_prompt,
            skill_note=_build_skill_note(agent),
        )


def build(ctx: Any, params: dict | None = None) -> PromptContextMiddleware:
    """工厂：1.3.5 registry 只传 ctx，本件无静态参数。"""
    return PromptContextMiddleware(ctx, params)
