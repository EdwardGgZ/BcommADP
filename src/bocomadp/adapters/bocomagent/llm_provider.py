"""场景码感知的 E-LLM key provider。

SDK 1.3.1 的主对话模型构造时固定写入全局 ``ELLM_SCENE_CODE``，但 ``EllmKeyProvider``
本身支持按每次调用传入的场景码派生/刷新独立凭证记录。这里在 SDK 装配完成后
包装其 provider：优先使用平台请求上下文解析的场景码，其次使用 SDK 的
``resolve_agent_scene_code(request_agent)``，最后保留调用方传入值。这样智能体与
编排配置的场景码在领 key、401 刷新和失效重建时统一生效，不改 SDK 装配逻辑。
"""

from __future__ import annotations

from typing import Any

from .scene_code import current_scene_code


class SceneAwareKeyProvider:
    """按当前请求场景码委托 SDK EllmKeyProvider 执行。"""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    @property
    def credential_id(self) -> str:
        return str(getattr(self._inner, "credential_id", "") or "")

    def _effective_scene_code(self, scene_code: str = "") -> str:
        override = current_scene_code()
        if override:
            return override
        try:
            from bocomagent.common.core.request_agent import get_request_agent
            from bocomagent.providers.llm.role_resolver import (
                resolve_agent_scene_code,
            )

            resolved = resolve_agent_scene_code(get_request_agent())
            if resolved:
                return str(resolved).strip()
        except Exception:  # noqa: BLE001 - 上下文不可用时沿用调用方传入值
            pass
        return str(scene_code or "").strip()

    def eligible(
        self, role: str, api_key_source: str, scene_code: str = ""
    ) -> bool:
        return self._inner.eligible(
            role, api_key_source, self._effective_scene_code(scene_code)
        )

    async def get_valid_key(
        self,
        consumer: str,
        role: str,
        api_key_source: str,
        *,
        scene_code: str = "",
    ):
        return await self._inner.get_valid_key(
            consumer,
            role,
            api_key_source,
            scene_code=self._effective_scene_code(scene_code),
        )

    async def force_refresh(self, scene_code: str = ""):
        return await self._inner.force_refresh(
            self._effective_scene_code(scene_code)
        )

    async def invalidate(self, scene_code: str = "") -> None:
        await self._inner.invalidate(self._effective_scene_code(scene_code))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def install_scene_aware_llm_provider() -> bool:
    """在 SDK 动态 key 已装配时替换为场景码感知 provider；幂等。"""
    from bocomagent.providers.ellm_key import configure_provider, get_provider
    from bocomagent.providers.llm.ellm_bridge import register_key_provider

    inner = get_provider()
    if inner is None or isinstance(inner, SceneAwareKeyProvider):
        return False
    wrapped = SceneAwareKeyProvider(inner)
    configure_provider(wrapped)
    register_key_provider(wrapped)
    return True
