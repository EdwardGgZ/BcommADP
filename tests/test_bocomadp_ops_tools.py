"""排障助手只读诊断工具测试（不依赖真实 SDK）。"""

from __future__ import annotations

import asyncio
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from bocomadp.products import ops_tools


def _now_iso(delta_hours: int = 0) -> str:
    moment = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(
        hours=delta_hours
    )
    return moment.isoformat(timespec="microseconds")


class _FakeManageClient:
    def __init__(self) -> None:
        self.agents = [
            {
                "agent_code": "a-1",
                "name": "助手A",
                "description": "desc",
                "model_name": "m1",
                "status": 1,
                "created_by": "alice",
                "system_prompt": "不应返回的提示词",
            },
            {
                "agent_code": "a-2",
                "name": "助手B",
                "description": "desc2",
                "model_name": "",
                "status": 1,
                "created_by": "bob",
            },
            {
                "agent_code": "a-3",
                "name": "其他应用",
                "description": "other",
                "model_name": "m3",
                "status": 1,
                "created_by": "carol",
            },
        ]
        self.profiles = {
            "a-1": {
                "agent": {
                    "agent_code": "a-1",
                    "name": "助手A",
                    "description": "desc",
                    "system_prompt": "秘密提示词" * 100,
                    "model_name": "",
                    "scene_code": "SCENE_1",
                    "status": 1,
                    "local_tools": [],
                },
                "config": {"workspace": None},
                "skills": [
                    {"skill_code": "doc-processing", "skill_name": "文档"}
                ],
                "tools": [
                    {"tool_code": "mcp-a", "tool_name": "工具A", "tool_filter": None}
                ],
            }
        }
        self.sessions = [
            {
                "id": "s1",
                "agentCode": "a-1",
                "userId": "alice",
                "updatedAt": "2026-12-25T10:00:00",
            },
            {
                "id": "s-ops",
                "agentCode": "_ops-assistant",
                "userId": "alice",
                "updatedAt": "2026-12-25T11:00:00",
            },
        ]
        self.messages = {
            "s1": [
                {
                    "id": "m-user",
                    "role": "user",
                    "content": "智能体超时了",
                    "createdAt": "2026-12-25T09:58:00",
                },
                {
                    "id": "m-err",
                    "role": "assistant",
                    "content": "",
                    "createdAt": "2026-12-25T09:59:00",
                    "finishedReason": "error",
                    "error": {"type": "connection", "message": "E-LLM timeout"},
                },
                {
                    "id": "m-empty",
                    "role": "assistant",
                    "content": "",
                    "createdAt": "2026-12-25T10:00:00",
                },
                {
                    "id": "m-tool",
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_call",
                            "id": "t1",
                            "name": "slow_tool",
                            "input": {},
                        },
                        {
                            "type": "tool_result",
                            "id": "t1",
                            "output": [
                                {"type": "text", "text": "tool failed: timeout"}
                            ],
                        },
                    ],
                    "createdAt": "2026-12-25T10:01:00",
                },
                {
                    "id": "m-ok",
                    "role": "assistant",
                    "content": "这是正常回答，没有错误",
                    "createdAt": "2026-12-25T10:02:00",
                },
            ],
            "s-ops": [
                {
                    "id": "m-ops",
                    "role": "assistant",
                    "content": "",
                    "error": "should be skipped",
                }
            ],
        }
        self.message_calls: list[dict] = []
        self.session_calls: list[dict] = []
        self.fail_messages: set[str] = set()

    async def list_agents(self, *, limit=1000, offset=0, keyword=None):
        items = self.agents
        if keyword:
            items = [
                item
                for item in items
                if keyword in str(item.get("name") or "")
                or keyword in str(item.get("description") or "")
            ]
        return {"items": items, "total": len(items)}

    async def get_profile(self, code: str):
        return self.profiles[code]

    async def get_agent(self, code: str):
        for item in self.agents:
            if item["agent_code"] == code:
                return {"item": dict(item)}
        from bocomadp.sdk.manage_client import ManageClientError

        raise ManageClientError(404, '{"detail":"agent_not_found"}')

    async def list_sdk_sessions_for_user(
        self, identity_headers: dict, *, limit: int = 1000
    ):
        self.session_calls.append(
            {"headers": dict(identity_headers), "limit": limit}
        )
        return self.sessions[:limit]

    async def list_session_messages(
        self,
        session_id: str,
        *,
        limit: int = 1000,
        identity_headers: dict | None = None,
    ):
        self.message_calls.append(
            {
                "session_id": session_id,
                "limit": limit,
                "headers": dict(identity_headers or {}),
            }
        )
        if session_id in self.fail_messages:
            from bocomadp.sdk.manage_client import ManageClientError

            raise ManageClientError(403, '{"detail":"not_authorized"}')
        return self.messages.get(session_id, [])[:limit]


class OpsToolsTests(unittest.TestCase):
    def _run(self, coro_factory, *, operator="reviewer", allowed=True, client=None):
        client = client or _FakeManageClient()
        with patch.object(ops_tools, "_client", return_value=client), patch.object(
            ops_tools, "_operator", return_value=operator
        ), patch.object(
            ops_tools,
            "_context_params",
            return_value={"guwp_token": "tk-1", "login_name": "rev"},
        ), patch(
            "bocomadp.products.identity.is_reviewer",
            new=AsyncMock(return_value=allowed),
        ):
            result = json.loads(asyncio.run(coro_factory()))
        return client, result

    def test_regular_user_search_runbook_allowed(self) -> None:
        _, result = self._run(
            lambda: ops_tools.search_runbook("超时"),
            operator="alice",
            allowed=False,
        )
        self.assertTrue(result["success"])

    def test_regular_user_list_agents_only_visible(self) -> None:
        async def scenario():
            with patch.object(
                ops_tools,
                "_published_codes",
                new=AsyncMock(return_value={"a-2"}),
            ):
                from bocomadp.products import ops_tools as mod

                return await mod.list_agents()

        _, result = self._run(scenario, operator="alice", allowed=False)
        self.assertTrue(result["success"])
        self.assertEqual(
            {item["agent_code"] for item in result["items"]},
            {"a-1", "a-2"},
        )
        self.assertEqual(result["scope"], "visible")

    def test_regular_user_list_agents_without_published_only_own(self) -> None:
        async def scenario():
            with patch.object(
                ops_tools,
                "_published_codes",
                new=AsyncMock(return_value=set()),
            ):
                from bocomadp.products import ops_tools as mod

                return await mod.list_agents()

        _, result = self._run(scenario, operator="alice", allowed=False)
        self.assertEqual(
            [item["agent_code"] for item in result["items"]], ["a-1"]
        )

    def test_regular_user_profile_own_full_and_other_published_summary(
        self,
    ) -> None:
        async def own():
            with patch.object(
                ops_tools, "_is_published", new=AsyncMock(return_value=False)
            ), patch.object(
                ops_tools,
                "_agent_concurrency",
                new=AsyncMock(return_value={"containers": 1}),
            ):
                from bocomadp.products import ops_tools as mod

                return await mod.get_agent_profile("a-1")

        _, own_res = self._run(own, operator="alice", allowed=False)
        self.assertTrue(own_res["success"])
        self.assertEqual(own_res["skills"][0]["skill_code"], "doc-processing")
        self.assertNotIn("system_prompt", own_res)

        async def other_published():
            with patch.object(
                ops_tools, "_is_published", new=AsyncMock(return_value=True)
            ), patch.object(
                ops_tools,
                "_agent_concurrency",
                new=AsyncMock(return_value={"containers": 1}),
            ):
                from bocomadp.products import ops_tools as mod

                return await mod.get_agent_profile("a-2")

        _, pub_res = self._run(other_published, operator="alice", allowed=False)
        self.assertTrue(pub_res["success"])
        self.assertEqual(pub_res["scope"], "public_summary")
        self.assertTrue(pub_res["published"])
        self.assertNotIn("skills", pub_res)
        self.assertNotIn("tools", pub_res)
        self.assertNotIn("scene_code", pub_res)

        async def other_unpublished():
            with patch.object(
                ops_tools, "_is_published", new=AsyncMock(return_value=False)
            ):
                from bocomadp.products import ops_tools as mod

                return await mod.get_agent_profile("a-2")

        _, denied = self._run(other_unpublished, operator="alice", allowed=False)
        self.assertFalse(denied["success"])
        self.assertIn("无权访问", denied["error"])

    def test_regular_user_alerts_scoped_without_global_metrics(self) -> None:
        history = {
            "items": [
                {
                    "id": "a1",
                    "rule_id": "r",
                    "agent_code": "a-1",
                    "scope": "agent:a-1",
                    "last_seen_at": _now_iso(1),
                },
                {
                    "id": "a2",
                    "rule_id": "r",
                    "agent_code": "a-2",
                    "scope": "agent:a-2",
                    "last_seen_at": _now_iso(1),
                },
                {
                    "id": "a3",
                    "rule_id": "r",
                    "agent_code": "a-3",
                    "scope": "agent:a-3",
                    "last_seen_at": _now_iso(1),
                },
                {
                    "id": "global",
                    "rule_id": "g",
                    "agent_code": "",
                    "scope": "global",
                    "last_seen_at": _now_iso(1),
                },
            ],
            "total": 4,
        }
        metrics = {
            "data_available": True,
            "window_minutes": 15,
            "generated_at": _now_iso(),
            "samples": [
                {
                    "metric": "first_token_latency_ms",
                    "scope": "agent:a-1",
                    "value": 5000,
                },
                {
                    "metric": "first_token_latency_ms",
                    "scope": "agent:a-2",
                    "value": 4000,
                },
                {
                    "metric": "first_token_latency_ms",
                    "scope": "agent:a-3",
                    "value": 3000,
                },
                {
                    "metric": "concurrency_utilization",
                    "scope": "global",
                    "value": 0.2,
                },
            ],
        }

        async def scenario():
            with patch.object(
                ops_tools,
                "_visible_codes",
                new=AsyncMock(return_value={"a-1", "a-2"}),
            ), patch(
                "bocomadp.alerting.store.list_history",
                new=AsyncMock(return_value=history),
            ), patch(
                "bocomadp.alerting.metrics.collect",
                new=AsyncMock(return_value=metrics),
            ):
                from bocomadp.products import ops_tools as mod

                return await mod.get_agent_alerts()

        _, result = self._run(scenario, operator="alice", allowed=False)
        self.assertTrue(result["success"])
        self.assertEqual(
            [item["id"] for item in result["items"]], ["a1", "a2"]
        )
        scopes = {
            item["scope"] for item in result["metrics"]["samples"]
        }
        self.assertEqual(scopes, {"agent:a-1", "agent:a-2"})
        self.assertNotIn("global", scopes)
        self.assertEqual(result["scope"], "visible")

        async def denied():
            with patch.object(
                ops_tools,
                "_can_view_agent",
                new=AsyncMock(return_value=False),
            ):
                from bocomadp.products import ops_tools as mod

                return await mod.get_agent_alerts(agent_code="a-3")

        _, denied_result = self._run(denied, operator="alice", allowed=False)
        self.assertFalse(denied_result["success"])
        self.assertIn("无权查看", denied_result["error"])

    def test_regular_user_runtime_requires_visible_agent(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import concurrency_config
        from bocomadp.adapters.bocomagent.session_slot import (
            session_slot_workspace as slot_mod,
        )
        from bocomadp.alerting import signals

        runtime = MagicMock()
        runtime.snapshot = AsyncMock(
            return_value=[
                {"state": "busy", "owner": "a-1"},
                {"state": "busy", "owner": "a-2"},
                {"state": "idle", "owner": ""},
            ]
        )

        async def scenario():
            with patch.object(
                concurrency_config,
                "get_concurrency",
                new=AsyncMock(
                    return_value={"target_code": "a-1", "containers": 2}
                ),
            ), patch.object(
                concurrency_config,
                "scene_containers",
                new=AsyncMock(return_value=2),
            ), patch.object(
                signals, "redis_available", new=AsyncMock(return_value=True)
            ), patch.object(
                slot_mod, "slot_mode_enabled", return_value=True
            ), patch.object(
                slot_mod, "current_slot_runtime", return_value=runtime
            ), patch.object(
                ops_tools, "_is_published", new=AsyncMock(return_value=False)
            ):
                from bocomadp.products import ops_tools as mod

                return await mod.get_runtime_status("a-1")

        _, result = self._run(scenario, operator="alice", allowed=False)
        self.assertTrue(result["success"])
        self.assertEqual(result["scope"], "user_summary")
        self.assertEqual(result["slots"]["agent_busy"], 1)
        self.assertNotIn("max_containers", result)
        self.assertNotIn("global_limits", result)
        self.assertNotIn("redis_available", result)
        self.assertNotIn("busy_by_owner", result["slots"])
        self.assertTrue(result["platform_available"])

        async def no_code():
            from bocomadp.products import ops_tools as mod

            return await mod.get_runtime_status()

        _, no_code_result = self._run(no_code, operator="alice", allowed=False)
        self.assertFalse(no_code_result["success"])
        self.assertIn("请指定", no_code_result["error"])

        async def denied():
            with patch.object(
                ops_tools, "_is_published", new=AsyncMock(return_value=False)
            ):
                from bocomadp.products import ops_tools as mod

                return await mod.get_runtime_status("a-2")

        _, denied_result = self._run(denied, operator="alice", allowed=False)
        self.assertFalse(denied_result["success"])
        self.assertIn("无权查看", denied_result["error"])

    def test_session_errors_allowed_for_regular_user(self) -> None:
        client = _FakeManageClient()
        _, result = self._run(
            lambda: ops_tools.get_session_errors(session_id="s1"),
            operator="alice",
            allowed=False,
            client=client,
        )
        self.assertTrue(result["success"])
        self.assertIn("m-err", [item["message_id"] for item in result["items"]])

    def test_anonymous_rejected(self) -> None:
        _, result = self._run(
            lambda: ops_tools.list_agents(), operator="", allowed=False
        )
        self.assertFalse(result["success"])
        self.assertIn("无法识别当前用户身份", result["error"])

    def test_direct_login_operator_recognized(self) -> None:
        ctx = MagicMock()
        ctx.user_id.return_value = ""
        ctx.params.return_value = {"adp_direct_user": "admin"}
        with patch.object(ops_tools, "get_session_context", return_value=ctx):
            self.assertEqual(ops_tools._operator(), "admin")

    def test_output_redacts_credentials(self) -> None:
        raw = (
            '{"api_key": "sk-abc123", "authorization": "Bearer tok.xyz", '
            '"url": "https://mcp.local/mcp?key=secret123"}'
        )
        clipped = ops_tools._clip(raw)
        self.assertNotIn("sk-abc123", clipped)
        self.assertNotIn("tok.xyz", clipped)
        self.assertNotIn("secret123", clipped)
        self.assertIn("[REDACTED]", clipped)
        ok = json.loads(ops_tools._ok(detail=raw))
        self.assertNotIn("sk-abc123", ok["detail"])

    def test_list_agents_returns_trimmed_fields(self) -> None:
        _, result = self._run(lambda: ops_tools.list_agents(keyword="助手"))
        self.assertTrue(result["success"])
        self.assertEqual(result["total"], 2)
        item = result["items"][0]
        self.assertEqual(item["agent_code"], "a-1")
        self.assertEqual(item["name"], "助手A")
        self.assertIn("model_name", item)
        self.assertNotIn("system_prompt", item)

    def test_get_agent_profile_hides_prompt_and_warns(self) -> None:
        async def scenario():
            with patch.object(
                ops_tools, "_is_published", new=AsyncMock(return_value=False)
            ), patch.object(
                ops_tools,
                "_agent_concurrency",
                new=AsyncMock(return_value={"containers": 1, "configured": False}),
            ):
                from bocomadp.products import ops_tools as mod

                return await mod.get_agent_profile("a-1")

        _, result = self._run(scenario)
        self.assertTrue(result["success"])
        self.assertEqual(result["agent_code"], "a-1")
        self.assertNotIn("system_prompt", result)
        self.assertGreater(result["system_prompt_chars"], 0)
        self.assertEqual(result["skills"][0]["skill_code"], "doc-processing")
        self.assertEqual(result["tools"][0]["tool_code"], "mcp-a")
        self.assertFalse(result["published"])
        warnings = " ".join(result["config_warnings"])
        self.assertIn("模型", warnings)
        self.assertIn("发布", warnings)

    def test_get_agent_profile_requires_agent_code(self) -> None:
        _, result = self._run(lambda: ops_tools.get_agent_profile(""))
        self.assertFalse(result["success"])
        self.assertIn("agent_code 不能为空", result["error"])

    def test_session_errors_by_session_id(self) -> None:
        client = _FakeManageClient()
        _, result = self._run(
            lambda: ops_tools.get_session_errors(session_id="s1"),
            client=client,
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["session_id"], "s1")
        self.assertEqual(result["scanned_messages"], 5)
        items = result["items"]
        ids = [item["message_id"] for item in items]
        self.assertIn("m-err", ids)
        self.assertIn("m-empty", ids)
        self.assertIn("m-tool", ids)
        self.assertNotIn("m-ok", ids)
        err_item = next(item for item in items if item["message_id"] == "m-err")
        self.assertEqual(err_item["finished_reason"], "error")
        self.assertIn("E-LLM timeout", err_item["error"])
        tool_item = next(item for item in items if item["message_id"] == "m-tool")
        self.assertEqual(tool_item["tool_errors"], 1)
        self.assertEqual(tool_item["tool_error_names"], ["slow_tool"])
        # 身份头透传给 SDK，由 SDK 做会话归属校验
        call = client.message_calls[0]
        self.assertEqual(call["headers"]["guwp-token"], "tk-1")
        self.assertEqual(call["headers"]["usercode"], "reviewer")

    def test_session_errors_by_agent_skips_ops_assistant(self) -> None:
        client = _FakeManageClient()
        _, result = self._run(
            lambda: ops_tools.get_session_errors(agent_code="a-1"),
            client=client,
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["checked_sessions"], 1)
        self.assertEqual(
            [call["session_id"] for call in client.message_calls], ["s1"]
        )
        self.assertEqual(result["items"][0]["agent_code"], "a-1")

    def test_session_errors_reports_sdk_permission_denied(self) -> None:
        client = _FakeManageClient()
        client.fail_messages.add("s1")
        _, result = self._run(
            lambda: ops_tools.get_session_errors(session_id="s1"),
            client=client,
        )
        self.assertFalse(result["success"])
        self.assertIn("读取会话消息失败", result["error"])
        self.assertIn("会话所属用户", result["error"])

    def test_alerts_filter_by_hours_and_include_metrics(self) -> None:
        history = {
            "items": [
                {
                    "id": "new",
                    "rule_id": "first_token_slow",
                    "metric": "first_token_latency_ms",
                    "scope": "agent:a-1",
                    "agent_code": "a-1",
                    "severity": "warning",
                    "status": "active",
                    "value": 5000,
                    "threshold": 3000,
                    "message": "首 token 延迟过高",
                    "last_seen_at": _now_iso(1),
                },
                {
                    "id": "old",
                    "rule_id": "old",
                    "agent_code": "a-1",
                    "last_seen_at": _now_iso(48),
                },
            ],
            "total": 2,
        }
        metrics = {
            "data_available": True,
            "window_minutes": 15,
            "generated_at": _now_iso(),
            "samples": [
                {"metric": "first_token_latency_ms", "scope": "agent:a-1", "value": 5000},
                {"metric": "concurrency_utilization", "scope": "global", "value": 0.2},
                {"metric": "concurrency_utilization", "scope": "other", "value": 0.9},
            ],
        }
        with patch(
            "bocomadp.alerting.store.list_history",
            new=AsyncMock(return_value=history),
        ), patch(
            "bocomadp.alerting.metrics.collect",
            new=AsyncMock(return_value=metrics),
        ):
            _, result = self._run(
                lambda: ops_tools.get_agent_alerts(agent_code="a-1", hours=24)
            )
        self.assertTrue(result["success"])
        self.assertEqual([item["id"] for item in result["items"]], ["new"])
        self.assertEqual(result["matched_total"], 1)
        scopes = [item["scope"] for item in result["metrics"]["samples"]]
        self.assertIn("agent:a-1", scopes)
        self.assertIn("global", scopes)
        self.assertNotIn("other", scopes)

    def test_alerts_metrics_failure_does_not_fail_tool(self) -> None:
        with patch(
            "bocomadp.alerting.store.list_history",
            new=AsyncMock(return_value={"items": [], "total": 0}),
        ), patch(
            "bocomadp.alerting.metrics.collect",
            new=AsyncMock(side_effect=RuntimeError("redis down")),
        ):
            _, result = self._run(lambda: ops_tools.get_agent_alerts())
        self.assertTrue(result["success"])
        self.assertEqual(result["items"], [])
        self.assertIn("redis down", result["metrics"]["error"])

    def test_runtime_status_summarizes_slots(self) -> None:
        from bocomadp.adapters.bocomagent.concurrency import concurrency_config
        from bocomadp.adapters.bocomagent.session_slot import (
            session_slot_workspace as slot_mod,
        )
        from bocomadp.alerting import signals

        runtime = MagicMock()
        runtime.snapshot = AsyncMock(
            return_value=[
                {"state": "busy", "owner": "a-1"},
                {"state": "busy", "owner": "a-1"},
                {"state": "busy", "owner": "debug"},
                {"state": "idle", "owner": ""},
            ]
        )
        with patch.object(
            concurrency_config, "max_containers", return_value=10
        ), patch.object(
            concurrency_config, "debug_containers", return_value=2
        ), patch.object(
            concurrency_config, "per_user_sessions", return_value=3
        ), patch.object(
            concurrency_config,
            "get_global_limits",
            new=AsyncMock(return_value={"max_containers": 10, "debug_containers": 2, "per_user_sessions": 3}),
        ), patch.object(
            concurrency_config,
            "get_concurrency",
            new=AsyncMock(return_value={"target_code": "a-1", "containers": 2}),
        ), patch.object(
            concurrency_config, "scene_containers", new=AsyncMock(return_value=2)
        ), patch.object(
            signals, "redis_available", new=AsyncMock(return_value=True)
        ), patch.object(
            slot_mod, "slot_mode_enabled", return_value=True
        ), patch.object(
            slot_mod, "current_slot_runtime", return_value=runtime
        ):
            _, result = self._run(
                lambda: ops_tools.get_runtime_status(agent_code="a-1")
            )
        self.assertTrue(result["success"])
        self.assertEqual(result["max_containers"], 10)
        self.assertTrue(result["redis_available"])
        self.assertTrue(result["slots"]["enabled"])
        self.assertEqual(result["slots"]["total"], 4)
        self.assertEqual(result["slots"]["busy"], 3)
        self.assertEqual(result["slots"]["idle"], 1)
        self.assertEqual(result["slots"]["busy_by_owner"]["a-1"], 2)
        self.assertEqual(result["slots"]["agent_busy"], 2)
        self.assertEqual(result["concurrency"]["containers"], 2)

    def test_search_runbook_matches_timeout(self) -> None:
        _, result = self._run(lambda: ops_tools.search_runbook("超时"))
        self.assertTrue(result["success"])
        self.assertIn("agent-timeout", [item["id"] for item in result["items"]])
        self.assertGreater(len(result["available_topics"]), 0)

        _, empty = self._run(lambda: ops_tools.search_runbook(""))
        self.assertTrue(empty["success"])
        self.assertGreater(len(empty["items"]), 0)

    def test_tool_specs_registered_for_ops_assistant(self) -> None:
        from bocomadp.products import agent_tools

        bindings: list[tuple[str, list[str] | None]] = []

        class _RuntimeTools:
            async def register(
                self,
                name,
                func,
                *,
                description,
                json_schema,
                agent_codes=None,
            ) -> None:
                bindings.append((name, agent_codes))

        with patch.object(
            agent_tools, "get_runtime_tools", return_value=_RuntimeTools()
        ):
            asyncio.run(agent_tools.register_platform_tools())
        ops_names = {
            name
            for name, codes in bindings
            if codes == ["_ops-assistant"]
        }
        self.assertEqual(ops_names, set(ops_tools.TOOL_NAMES))
        creator_names = {
            name for name, codes in bindings if codes == ["_agent-creator"]
        }
        self.assertFalse(ops_names & creator_names)


if __name__ == "__main__":
    unittest.main()
