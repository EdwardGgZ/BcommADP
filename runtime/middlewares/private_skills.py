# -*- coding: utf-8 -*-
"""私有技能注入中间件：按会话用户与智能体把已绑定私有技能注入系统提示词。

私有技能存平台侧用户空间（``platform_skills``），不写 SDK 全局
``skill_config``；因此不能依赖 SDK 的全局技能快照。这里在 Agent 构建时
由框架把 ``user_id`` / ``agent_code`` 注入中间件上下文，``on_system_prompt``
按当前会话用户读取其绑定到当前智能体的私有技能，并追加到 system prompt。

启用方式（零改 whl）：在 ``app_env`` 的 ``MIDDLEWARE_MODULES`` 追加
``middlewares.private_skills``（1.3.5 registry 参数内化在 ``_DEFAULTS``，
装配顺序即声明顺序）。
"""

from __future__ import annotations

import logging
from typing import Any

from agentscope.middleware import MiddlewareBase

logger = logging.getLogger("as")

MIDDLEWARE_NAME = "private_skills"

_DEFAULTS = {"max_chars": 24000}


def validate_params(params: dict) -> None:
    if not isinstance(params, dict):
        raise ValueError("params 必须是映射")
    unknown = set(params) - set(_DEFAULTS)
    if unknown:
        raise ValueError(f"未知参数: {sorted(unknown)}")
    max_chars = params.get("max_chars", _DEFAULTS["max_chars"])
    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or max_chars <= 0:
        raise ValueError("max_chars 必须是正整数")


class PrivateSkillsMiddleware(MiddlewareBase):
    """把当前用户绑定到当前智能体的私有技能追加到系统提示词。"""

    def __init__(self, ctx: Any, params: dict | None = None) -> None:
        merged = {**_DEFAULTS, **(params or {})}
        self._agent_code = str(getattr(ctx, "agent_code", "") or "")
        self._user_id = str(getattr(ctx, "user_id", "") or "").strip()
        self._max_chars = int(merged["max_chars"])

    async def _resolve_user_id(self) -> str:
        if self._user_id and self._user_id.lower() != "anonymous":
            return self._user_id
        try:
            from bocomadp.adapters.bocomagent import get_session_context

            return get_session_context().user_id()
        except Exception:  # noqa: BLE001 - 身份读取失败按无私有技能处理
            return ""

    @staticmethod
    def _render(skills: list[dict[str, Any]], max_chars: int) -> str:
        blocks: list[str] = []
        used = 0
        for skill in skills:
            code = str(skill.get("skill_code") or "")
            name = str(skill.get("skill_name") or code)
            markdown = str(skill.get("markdown") or "").strip()
            if not markdown:
                continue
            body = markdown
            remaining = max_chars - used
            if remaining <= 0:
                break
            if len(body) > remaining:
                body = body[: max(remaining - 20, 0)] + "\n...(内容已截断)"
            block = f"### 私有技能：{name}（{code}）\n{body}"
            blocks.append(block)
            used += len(block)
        if not blocks:
            return ""
        return (
            "\n<private-skills>\n"
            "以下私有技能已绑定到当前智能体，请按需遵循其操作规范；"
            "如需其配套脚本或参考资料，调用 platform_get_skill(skill_code) 获取。\n\n"
            + "\n\n".join(blocks)
            + "\n</private-skills>\n"
        )

    async def on_system_prompt(self, agent: Any, current_prompt: str) -> str:
        if not self._agent_code:
            return current_prompt
        user_id = await self._resolve_user_id()
        if not user_id:
            return current_prompt
        try:
            from bocomadp.services.skill_service import load_runtime_skills

            skills = await load_runtime_skills(user_id, self._agent_code)
        except Exception as exc:  # noqa: BLE001 - 私有技能注入失败不阻断对话
            logger.warning(
                "[PrivateSkills] load skills failed agent=%s user=%s: %s",
                self._agent_code,
                user_id,
                exc,
            )
            return current_prompt
        if not skills:
            return current_prompt
        note = self._render(skills, self._max_chars)
        if not note:
            return current_prompt
        return current_prompt + note


def build(ctx: Any, params: dict | None = None) -> PrivateSkillsMiddleware:
    """工厂：1.3.5 registry 只传 ctx，参数内化在 _DEFAULTS。"""
    return PrivateSkillsMiddleware(ctx, _DEFAULTS if params is None else params)
