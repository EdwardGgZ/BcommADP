"""请求级 E-LLM 场景码解析与 key provider 适配测试。"""

from __future__ import annotations

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from bocomadp.adapters.bocomagent import scene_code as scene_ctx
from bocomadp.adapters.bocomagent.llm_provider import SceneAwareKeyProvider


class _InnerProvider:
    credential_id = "ELLMCRED"

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def eligible(self, role: str, api_key_source: str, scene_code: str = "") -> bool:
        self.calls.append(("eligible", role, api_key_source, scene_code))
        return bool(scene_code)

    async def get_valid_key(
        self,
        consumer: str,
        role: str,
        api_key_source: str,
        *,
        scene_code: str = "",
    ):
        self.calls.append(("get", consumer, role, api_key_source, scene_code))
        return f"key:{scene_code}"

    async def force_refresh(self, scene_code: str = ""):
        self.calls.append(("force", scene_code))
        return f"fresh:{scene_code}"

    async def invalidate(self, scene_code: str = "") -> None:
        self.calls.append(("invalidate", scene_code))


class SceneAwareKeyProviderTests(unittest.TestCase):
    def test_context_scene_code_overrides_passed_value(self) -> None:
        inner = _InnerProvider()
        provider = SceneAwareKeyProvider(inner)
        token = scene_ctx.bind_current_scene_code("P_AGENT")
        try:
            self.assertTrue(provider.eligible("chat", "env_global", "P_GLOBAL"))
            self.assertEqual(
                asyncio.run(
                    provider.get_valid_key(
                        "chat", "chat", "env_global", scene_code="P_GLOBAL"
                    )
                ),
                "key:P_AGENT",
            )
            self.assertEqual(
                asyncio.run(provider.force_refresh("P_GLOBAL")), "fresh:P_AGENT"
            )
            asyncio.run(provider.invalidate("P_GLOBAL"))
        finally:
            scene_ctx.reset_current_scene_code(token)
        self.assertEqual(
            [call[-1] for call in inner.calls],
            ["P_AGENT", "P_AGENT", "P_AGENT", "P_AGENT"],
        )

    def test_request_agent_scene_used_when_context_absent(self) -> None:
        inner = _InnerProvider()
        provider = SceneAwareKeyProvider(inner)
        with (
            patch(
                "bocomagent.common.core.request_agent.get_request_agent",
                return_value="agent-1",
            ),
            patch(
                "bocomagent.providers.llm.role_resolver.resolve_agent_scene_code",
                return_value="P_AGENT",
            ) as resolve,
        ):
            key = asyncio.run(
                provider.get_valid_key(
                    "chat", "chat", "env_global", scene_code="P_GLOBAL"
                )
            )
        resolve.assert_called_once_with("agent-1")
        self.assertEqual(key, "key:P_AGENT")

    def test_falls_back_to_passed_value_without_override(self) -> None:
        inner = _InnerProvider()
        provider = SceneAwareKeyProvider(inner)
        with (
            patch(
                "bocomagent.common.core.request_agent.get_request_agent",
                return_value="",
            ),
            patch(
                "bocomagent.providers.llm.role_resolver.resolve_agent_scene_code",
                return_value="",
            ),
        ):
            key = asyncio.run(
                provider.get_valid_key(
                    "chat", "chat", "env_global", scene_code="P_DEFAULT"
                )
            )
        self.assertEqual(key, "key:P_DEFAULT")


class TargetSceneCodeTests(unittest.TestCase):
    def test_agent_target_reads_sdk_agent_scene_code(self) -> None:
        with patch.object(
            scene_ctx, "sdk_agent_scene_code", return_value="P_AGENT"
        ):
            scene = asyncio.run(
                scene_ctx.resolve_target_scene_code("agent", "agent-1")
            )
        self.assertEqual(scene, "P_AGENT")

    def test_orchestration_target_uses_its_unified_scene(self) -> None:
        repo = AsyncMock()
        repo.list = AsyncMock(
            return_value=[{"intent_type": "ORCH.1", "scene_code": "P_ORCH"}]
        )
        with (
            patch("bocomadp.products.store.get_product_repository", return_value=repo),
            patch.object(
                scene_ctx, "sdk_agent_scene_code", return_value="P_MAIN"
            ) as agent_scene,
        ):
            scene = asyncio.run(
                scene_ctx.resolve_target_scene_code(
                    "orchestration", "ORCH.1"
                )
            )
        agent_scene.assert_not_called()
        self.assertEqual(scene, "P_ORCH")

    def test_orchestration_without_scene_returns_empty_for_global_fallback(self) -> None:
        repo = AsyncMock()
        repo.list = AsyncMock(
            return_value=[{"intent_type": "ORCH.1", "scene_code": "unscoped"}]
        )
        with (
            patch("bocomadp.products.store.get_product_repository", return_value=repo),
            patch.object(
                scene_ctx, "sdk_agent_scene_code", return_value="P_MAIN"
            ) as agent_scene,
        ):
            scene = asyncio.run(
                scene_ctx.resolve_target_scene_code(
                    "orchestration", "ORCH.1"
                )
            )
        agent_scene.assert_not_called()
        self.assertEqual(scene, "")
