"""排障助手前置路由（方案 B）测试：规则分类与 HTTP 契约。"""

from __future__ import annotations

import asyncio
import unittest

from bocomadp.products import ops_routing


class ClassifyOpsQueryTests(unittest.TestCase):
    def test_timeout_matched(self) -> None:
        result = ops_routing.classify_ops_query("我的智能体超时了，一直转圈")
        self.assertTrue(result["matched"])
        self.assertEqual(result["agent_code"], "_ops-assistant")
        self.assertEqual(result["category"], "agent-timeout")
        self.assertTrue(result["matched_keywords"])

    def test_concurrency_limit_matched(self) -> None:
        result = ops_routing.classify_ops_query("提示并发上限，请求被拒绝")
        self.assertTrue(result["matched"])
        self.assertEqual(result["category"], "concurrency-limit")

    def test_reply_failed_matched(self) -> None:
        result = ops_routing.classify_ops_query("智能体回复失败了，模型调用失败")
        self.assertTrue(result["matched"])
        self.assertEqual(result["category"], "reply-failed")

    def test_tool_failed_matched(self) -> None:
        result = ops_routing.classify_ops_query("我的工具调用失败，mcp 报错")
        self.assertTrue(result["matched"])
        self.assertEqual(result["category"], "tool-failed")

    def test_english_timeout_matched(self) -> None:
        result = ops_routing.classify_ops_query("my agent timeout")
        self.assertTrue(result["matched"])
        self.assertEqual(result["category"], "agent-timeout")

    def test_create_intent_not_routed(self) -> None:
        result = ops_routing.classify_ops_query("帮我创建一个处理超时提醒的智能体")
        self.assertFalse(result["matched"])
        self.assertEqual(result["agent_code"], "")

    def test_create_intent_with_explicit_troubleshoot_still_routed(self) -> None:
        result = ops_routing.classify_ops_query("创建智能体后一直报错，帮我排查")
        self.assertTrue(result["matched"])
        self.assertEqual(result["agent_code"], "_ops-assistant")

    def test_unrelated_query_not_routed(self) -> None:
        result = ops_routing.classify_ops_query("今天天气怎么样")
        self.assertFalse(result["matched"])
        self.assertEqual(result["agent_code"], "")
        self.assertEqual(result["category"], "")

    def test_empty_query_not_routed(self) -> None:
        result = ops_routing.classify_ops_query("  ")
        self.assertFalse(result["matched"])
        self.assertEqual(result["reason"], "问题为空")


class AssistantRouteApiTests(unittest.TestCase):
    def _app(self):
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(ops_routing.router)
        return app

    def _request(self, method: str, path: str, *, json_body=None):
        import httpx

        async def run():
            transport = httpx.ASGITransport(app=self._app())
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                return await client.request(
                    method, path, json=json_body
                )

        return asyncio.run(run())

    def test_route_requires_authentication(self) -> None:
        resp = self._request(
            "POST",
            "/api/assistant/route",
            json_body={"query": "智能体超时"},
        )
        self.assertEqual(resp.status_code, 401)

    def test_route_matches_timeout_for_authenticated_user(self) -> None:
        resp = self._request(
            "POST",
            "/api/assistant/route?User=alice",
            json_body={"query": "我的智能体超时了"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["matched"])
        self.assertEqual(body["agent_code"], "_ops-assistant")
        self.assertEqual(body["category"], "agent-timeout")

    def test_route_unmatched_returns_empty_agent(self) -> None:
        resp = self._request(
            "POST",
            "/api/assistant/route?User=alice",
            json_body={"query": "今天天气怎么样"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertFalse(body["matched"])
        self.assertEqual(body["agent_code"], "")

    def test_route_rejects_empty_query(self) -> None:
        resp = self._request(
            "POST",
            "/api/assistant/route?User=alice",
            json_body={"query": ""},
        )
        self.assertEqual(resp.status_code, 422)


if __name__ == "__main__":
    unittest.main()
