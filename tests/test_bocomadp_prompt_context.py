"""平台公共系统提示词与请求级提示词上下文中间件测试。"""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from identity_support import install_test_identity

from bocomadp.products import system_prompts
from bocomadp.products.store import InMemoryProductRepository

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
from middlewares import prompt_context  # noqa: E402

_BASE_PROMPT = (
    "你是助手。\n"
    "<agent-skills><skill>skill-a</skill></agent-skills>\n"
    "<workspace>工作区说明</workspace>"
)


def _agent_with_user_text(text: str) -> SimpleNamespace:
    block = SimpleNamespace(type="text", text=text)
    msg = SimpleNamespace(role="user", content=[block])
    return SimpleNamespace(state=SimpleNamespace(context=[msg]))


def _api_app(repo: InMemoryProductRepository) -> FastAPI:
    app = FastAPI()
    install_test_identity(app)
    app.include_router(system_prompts.router)
    return app


class PromptContextComposeTests(unittest.TestCase):
    def test_custom_prompt_overrides_and_keeps_runtime_sections(self) -> None:
        result = prompt_context.compose_prompt(
            _BASE_PROMPT, custom_prompt="只回答是或否"
        )
        self.assertTrue(result.startswith("只回答是或否"))
        self.assertIn("<agent-skills><skill>skill-a</skill></agent-skills>", result)
        self.assertIn("<workspace>工作区说明</workspace>", result)

    def test_platform_prompt_replaces_placeholders(self) -> None:
        platform = "全局规范\n<用户提示词>\n<技能注入>\n<工作区>"
        result = prompt_context.compose_prompt(
            _BASE_PROMPT, platform_prompt=platform
        )
        self.assertIn("全局规范", result)
        self.assertIn("你是助手。", result)
        self.assertNotIn("<用户提示词>", result)
        self.assertNotIn("<技能注入>", result)
        self.assertNotIn("<工作区>", result)

    def test_platform_prompt_without_placeholders_appends_sections(self) -> None:
        result = prompt_context.compose_prompt(
            _BASE_PROMPT, platform_prompt="全局规范"
        )
        self.assertIn("全局规范", result)
        self.assertIn("你是助手。", result)
        self.assertIn("<agent-skills>", result)
        self.assertIn("<workspace>", result)

    def test_skill_note_from_last_user_message(self) -> None:
        agent = _agent_with_user_text(
            "@skill:sql-review 看下这段 SQL @SKILL:excel分析 对比数据"
        )
        note = prompt_context._build_skill_note(agent)
        self.assertIn("sql-review、excel分析", note)
        self.assertEqual(prompt_context._scan_skills("@skill:a@skill:b 问题"), [])


class PromptContextMiddlewareTests(unittest.TestCase):
    def test_agent_prompt_falls_back_to_global(self) -> None:
        async def run() -> None:
            repo = InMemoryProductRepository()
            with patch.object(
                system_prompts, "get_product_repository", return_value=repo
            ):
                await system_prompts.save_prompt("global", "全局默认")
                await system_prompts.save_prompt("agent-1", "智能体提示词")
                self.assertEqual(
                    await system_prompts.get_prompt("agent-1"), "智能体提示词"
                )
                self.assertEqual(
                    await system_prompts.get_prompt("agent-2"), "全局默认"
                )
                self.assertEqual(await system_prompts.get_prompt(), "全局默认")

        asyncio.run(run())

    def test_on_system_prompt_uses_global_prompt(self) -> None:
        async def run() -> None:
            repo = InMemoryProductRepository()
            mw = prompt_context.build(SimpleNamespace(agent_code="agent-1"), {})
            with patch.object(
                system_prompts, "get_product_repository", return_value=repo
            ), patch(
                "bocomadp.products.enterprise_tools.custom_params.get_custom_params",
                return_value={},
            ):
                await system_prompts.save_prompt("global", "全局规范")
                result = await mw.on_system_prompt(
                    _agent_with_user_text("你好"), _BASE_PROMPT
                )
            self.assertIn("全局规范", result)
            self.assertIn("<workspace>工作区说明</workspace>", result)

        asyncio.run(run())

    def test_on_system_prompt_custom_prompt_wins(self) -> None:
        async def run() -> None:
            mw = prompt_context.build(SimpleNamespace(agent_code="agent-1"), {})
            with patch(
                "bocomadp.products.enterprise_tools.custom_params.get_custom_params",
                return_value={"custom_prompt": "临时人格"},
            ):
                result = await mw.on_system_prompt(
                    _agent_with_user_text("@skill:sql-review 查询"), _BASE_PROMPT
                )
            self.assertTrue(result.startswith("临时人格"))
            self.assertIn("本次请求指定技能", result)
            self.assertIn("sql-review", result)

        asyncio.run(run())


class SystemPromptApiTests(unittest.TestCase):
    def _call(
        self,
        method: str,
        path: str,
        *,
        repo: InMemoryProductRepository | None = None,
        user: str = "admin",
        json_body: dict | None = None,
    ) -> httpx.Response:
        async def run() -> httpx.Response:
            store = repo or InMemoryProductRepository()
            with patch.object(
                system_prompts, "get_product_repository", return_value=store
            ), patch(
                "bocomadp.products.identity.get_product_repository",
                return_value=store,
            ):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=_api_app(store)),
                    base_url="http://test",
                ) as http:
                    return await http.request(
                        method,
                        path,
                        headers={"X-User-ID": user},
                        json=json_body,
                    )

        return asyncio.run(run())

    def test_global_crud_and_agent_override(self) -> None:
        repo = InMemoryProductRepository()
        self.assertEqual(
            self._call("GET", "/api/system-prompt/global", repo=repo).json()["content"],
            "",
        )
        self.assertEqual(
            self._call(
                "PUT",
                "/api/system-prompt/global",
                repo=repo,
                json_body={"content": "全局规范"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self._call("GET", "/api/system-prompt/global", repo=repo).json()["content"],
            "全局规范",
        )
        self.assertEqual(
            self._call(
                "PUT",
                "/api/system-prompt/agent-1",
                repo=repo,
                json_body={"content": "专属规范"},
            ).status_code,
            200,
        )
        agent_view = self._call("GET", "/api/system-prompt/agent-1", repo=repo).json()
        self.assertEqual(agent_view["content"], "专属规范")
        self.assertFalse(agent_view["is_default"])
        self.assertEqual(
            self._call("GET", "/api/system-prompt/agent-2", repo=repo).json()["content"],
            "全局规范",
        )
        self.assertEqual(
            self._call("DELETE", "/api/system-prompt/agent-1", repo=repo).status_code,
            200,
        )
        self.assertEqual(
            self._call("GET", "/api/system-prompt/agent-1", repo=repo).json()["content"],
            "全局规范",
        )
        self.assertEqual(
            self._call("GET", "/api/system-prompt", repo=repo).json()["total"], 1
        )

    def test_write_requires_reviewer(self) -> None:
        response = self._call(
            "PUT",
            "/api/system-prompt/global",
            user="alice",
            json_body={"content": "越权"},
        )
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
