"""预警告警单元测试：规则、信号、指标、状态、通知与评估状态机。"""

from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOCOMADP_STORAGE_BACKEND", "memory")

import httpx  # noqa: E402

from bocomadp.alerting import agents as agents_mod  # noqa: E402
from bocomadp.alerting import evaluator as evaluator_mod  # noqa: E402
from bocomadp.alerting import metrics as metrics_mod  # noqa: E402
from bocomadp.alerting import notifier as notifier_mod  # noqa: E402
from bocomadp.alerting import rules as rules_mod  # noqa: E402
from bocomadp.alerting import settings as settings_mod  # noqa: E402
from bocomadp.alerting import signals as signals_mod  # noqa: E402
from bocomadp.alerting import store as store_mod  # noqa: E402
from bocomadp.alerting.config import AlertingSettings  # noqa: E402
from bocomadp.alerting.evaluator import AlertEvaluator, agent_code_of  # noqa: E402
from bocomadp.products.store import reset_product_repository  # noqa: E402


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        reset_product_repository()
        signals_mod.reset_local()
        store_mod.reset_fallback()
        patcher = patch.object(
            signals_mod, "_redis", new=AsyncMock(return_value=None)
        )
        patcher.start()
        self.addCleanup(patcher.stop)


# ── 规则模型 ──────────────────────────────────────────────────────

class RuleModelTests(unittest.TestCase):
    def test_builtin_rules_cover_requirements(self) -> None:
        rules = rules_mod.validate_rules(rules_mod.builtin_rules())
        by_id = {rule["rule_id"]: rule for rule in rules}
        self.assertEqual(len(rules), 8)
        # 预警（warning）
        self.assertEqual(by_id["concurrency_near_limit"]["severity"], "warning")
        self.assertEqual(by_id["concurrency_near_limit"]["threshold"], 0.8)
        self.assertEqual(by_id["loop_near_limit"]["severity"], "warning")
        self.assertEqual(by_id["loop_near_limit"]["threshold"], 0.8)
        self.assertEqual(by_id["first_token_slow"]["severity"], "warning")
        self.assertEqual(by_id["first_token_slow"]["threshold"], 3000.0)
        # 告警（critical）
        for rule_id in (
            "concurrency_reached_limit",
            "concurrency_throttled",
            "loop_max_reached",
            "tool_call_failed",
            "knowledge_search_failed",
        ):
            self.assertEqual(by_id[rule_id]["severity"], "critical")
        self.assertNotIn("for_occurrences", rules[0])
        self.assertNotIn("cooldown_minutes", rules[0])

    def test_debounce_and_cooldown_fields_rejected(self) -> None:
        base = {
            "rule_id": "x",
            "metric": "tool_call_failed",
            "op": ">=",
            "threshold": 1,
        }
        with self.assertRaises(rules_mod.RuleError):
            rules_mod.validate_rule({**base, "for_occurrences": 2})
        with self.assertRaises(rules_mod.RuleError):
            rules_mod.validate_rule({**base, "cooldown_minutes": 10})

    def test_unknown_metric_and_field_rejected(self) -> None:
        with self.assertRaises(rules_mod.RuleError):
            rules_mod.validate_rule(
                {
                    "rule_id": "x",
                    "metric": "not_a_metric",
                    "op": ">=",
                    "threshold": 1,
                }
            )
        with self.assertRaises(rules_mod.RuleError):
            rules_mod.validate_rule(
                {
                    "rule_id": "x",
                    "metric": "tool_call_failed",
                    "op": ">=",
                    "threshold": 1,
                    "channels": ["webhook"],
                }
            )

    def test_scope_and_threshold_validation(self) -> None:
        with self.assertRaises(rules_mod.RuleError):
            rules_mod.validate_rule(
                {
                    "rule_id": "x",
                    "scope": "agent",
                    "metric": "tool_call_failed",
                    "threshold": 1,
                }
            )
        with self.assertRaises(rules_mod.RuleError):
            rules_mod.validate_rule(
                {
                    "rule_id": "x",
                    "scope": "global",
                    "agent_code": "a1",
                    "metric": "tool_call_failed",
                    "threshold": 1,
                }
            )
        with self.assertRaises(rules_mod.RuleError):
            rules_mod.validate_rule(
                {
                    "rule_id": "x",
                    "metric": "tool_call_failed",
                    "threshold": -1,
                }
            )

    def test_duplicate_identity_rejected(self) -> None:
        rule = {
            "rule_id": "dup",
            "metric": "tool_call_failed",
            "threshold": 1,
        }
        with self.assertRaises(rules_mod.RuleError):
            rules_mod.validate_rules([rule, dict(rule)])

    def test_agent_exception_replaces_global_rule(self) -> None:
        rules = rules_mod.validate_rules(
            [
                {
                    "rule_id": "tool_call_failed",
                    "metric": "tool_call_failed",
                    "threshold": 1,
                },
                {
                    "rule_id": "tool_call_failed",
                    "scope": "agent",
                    "agent_code": "agent-1",
                    "metric": "tool_call_failed",
                    "threshold": 5,
                    "enabled": False,
                },
            ]
        )
        picked = rules_mod.select_rule(rules, "tool_call_failed", "agent-1")
        self.assertIsNotNone(picked)
        self.assertEqual(picked["threshold"], 5)
        self.assertFalse(picked["enabled"])
        fallback = rules_mod.select_rule(rules, "tool_call_failed", "agent-2")
        self.assertEqual(fallback["threshold"], 1)
        self.assertIsNone(rules_mod.select_rule(rules, "missing", "agent-1"))

    def test_evaluate_condition(self) -> None:
        rule = {"op": ">=", "threshold": 0.8}
        self.assertTrue(rules_mod.evaluate_condition(rule, 0.8))
        self.assertFalse(rules_mod.evaluate_condition(rule, 0.5))
        self.assertIsNone(rules_mod.evaluate_condition(rule, None))

    def test_agent_code_of_scope(self) -> None:
        self.assertEqual(agent_code_of("agent:a1"), "a1")
        self.assertEqual(agent_code_of("a1"), "a1")
        self.assertEqual(agent_code_of("user:u1"), "")
        self.assertEqual(agent_code_of("global"), "")
        self.assertEqual(agent_code_of("debug"), "")
        self.assertEqual(agent_code_of("orchestration:INTENT"), "")


# ── 规则存储与版本 ────────────────────────────────────────────────

class RuleStoreTests(_Base):
    def test_seed_then_version_increments_on_write(self) -> None:
        async def run():
            first = await rules_mod.load_rules_versioned()
            saved = await rules_mod.save_rules(
                first["rules"], expected_version=first["version"]
            )
            reloaded = await rules_mod.load_rules_versioned()
            return first, saved, reloaded

        first, saved, reloaded = asyncio.run(run())
        self.assertEqual(first["version"], 1)
        self.assertEqual(saved["version"], 2)
        self.assertEqual(reloaded["version"], 2)
        self.assertEqual(len(reloaded["rules"]), len(first["rules"]))

    def test_version_conflict_rejected(self) -> None:
        async def run():
            first = await rules_mod.load_rules_versioned()
            await rules_mod.save_rules(
                first["rules"], expected_version=first["version"]
            )
            await rules_mod.save_rules(
                first["rules"], expected_version=first["version"]
            )

        with self.assertRaises(rules_mod.VersionConflict):
            asyncio.run(run())

    def test_create_duplicate_and_patch_identity(self) -> None:
        async def run():
            seeded = await rules_mod.load_rules_versioned()
            rule = {
                "rule_id": "tool_call_failed",
                "metric": "tool_call_failed",
                "threshold": 3,
            }
            with self.assertRaises(rules_mod.RuleExists):
                await rules_mod.create_rule(
                    rule, expected_version=seeded["version"]
                )
            custom = {
                "rule_id": "custom_rule",
                "metric": "tool_call_failed",
                "threshold": 3,
            }
            created = await rules_mod.create_rule(
                custom, expected_version=seeded["version"]
            )
            with self.assertRaises(rules_mod.RuleError):
                await rules_mod.patch_rule(
                    "custom_rule",
                    {"metric": "loop_exceeded"},
                    expected_version=created["version"],
                )
            patched = await rules_mod.patch_rule(
                "custom_rule", {"threshold": 9}, expected_version=created["version"]
            )
            with self.assertRaises(rules_mod.RuleNotFound):
                await rules_mod.patch_rule(
                    "missing_rule", {"threshold": 1}, expected_version=None
                )
            deleted = await rules_mod.delete_rule(
                "custom_rule", expected_version=patched["version"]
            )
            return created, patched, deleted

        created, patched, deleted = asyncio.run(run())
        self.assertEqual(created["rule"]["threshold"], 3)
        self.assertEqual(patched["rule"]["threshold"], 9)
        self.assertNotIn(
            "custom_rule", {rule["rule_id"] for rule in deleted["rules"]}
        )


# ── 信号采集 ──────────────────────────────────────────────────────

class SignalTests(_Base):
    def test_counter_and_gauge_windows(self) -> None:
        async def run():
            await signals_mod.incr(
                signals_mod.KIND_TOOL_CALL_FAILED, scope="agent:a1", amount=2
            )
            await signals_mod.incr(
                signals_mod.KIND_TOOL_CALL_FAILED, scope="agent:a1"
            )
            await signals_mod.observe(
                signals_mod.KIND_LOOP_UTILIZATION, 0.5, scope="agent:a1"
            )
            await signals_mod.observe(
                signals_mod.KIND_LOOP_UTILIZATION, 0.9, scope="agent:a1"
            )
            return (
                await signals_mod.window_counters(
                    signals_mod.KIND_TOOL_CALL_FAILED
                ),
                await signals_mod.window_gauges(
                    signals_mod.KIND_LOOP_UTILIZATION
                ),
            )

        counters, gauges = asyncio.run(run())
        self.assertEqual(counters["agent:a1"], 3)
        self.assertAlmostEqual(gauges["agent:a1"], 0.9)

    def test_emit_helpers_never_raise_without_loop(self) -> None:
        signals_mod.emit_counter(
            signals_mod.KIND_CONCURRENCY_THROTTLED, scope="user:u1"
        )
        signals_mod.emit_gauge(signals_mod.KIND_FIRST_TOKEN_LATENCY_MS, 3500.0)
        signals_mod.emit_gauge(signals_mod.KIND_FIRST_TOKEN_LATENCY_MS, "bad")

        async def run():
            return (
                await signals_mod.window_counters(
                    signals_mod.KIND_CONCURRENCY_THROTTLED
                ),
                await signals_mod.window_gauges(
                    signals_mod.KIND_FIRST_TOKEN_LATENCY_MS
                ),
            )

        counters, gauges = asyncio.run(run())
        self.assertEqual(counters["user:u1"], 1)
        self.assertAlmostEqual(gauges[""], 3500.0)

    def test_agent_code_of_tool_and_owner_scopes(self) -> None:
        self.assertEqual(agent_code_of("agent:a1:tool:query"), "a1")
        self.assertEqual(agent_code_of("a1:quota"), "a1")
        self.assertEqual(agent_code_of("a1:capacity"), "a1")
        self.assertEqual(agent_code_of("global:slot_quota"), "")
        self.assertEqual(agent_code_of("orchestration:INTENT:quota"), "")


# ── 运行期统计窗口配置 ────────────────────────────────────────────

class AlertSettingsTests(_Base):
    def test_window_minutes_persisted_and_used_by_collect(self) -> None:
        async def run():
            default = await settings_mod.load_window_minutes()
            saved = await settings_mod.save_window_minutes(12)
            loaded = await settings_mod.load_window_minutes()
            snapshot = await metrics_mod.collect()
            return default, saved, loaded, snapshot["window_minutes"]

        default, saved, loaded, collected = asyncio.run(run())
        self.assertEqual(default, 5)
        self.assertEqual(saved, 12)
        self.assertEqual(loaded, 12)
        self.assertEqual(collected, 12)

    def test_invalid_window_minutes_rejected(self) -> None:
        for bad in (0, 1441, "abc", True, 1.5):
            with self.assertRaises(settings_mod.SettingsError):
                asyncio.run(settings_mod.save_window_minutes(bad))


# ── 指标采样 ──────────────────────────────────────────────────────

class MetricsTests(_Base):
    def test_utilization_none_when_unlimited(self) -> None:
        self.assertIsNone(metrics_mod._utilization(3, 0))
        self.assertAlmostEqual(metrics_mod._utilization(2, 4), 0.5)

    def test_collect_reports_data_unavailable_and_signal_samples(self) -> None:
        async def run():
            await signals_mod.incr(
                signals_mod.KIND_KNOWLEDGE_SEARCH_FAILED, scope="global:knowledge"
            )
            await signals_mod.observe(
                signals_mod.KIND_FIRST_TOKEN_LATENCY_MS, 4200.0, scope="agent:a1"
            )
            return await metrics_mod.collect()

        snapshot = asyncio.run(run())
        self.assertFalse(snapshot["data_available"])
        by_metric = {
            (item["metric"], item["scope"]): item["value"]
            for item in snapshot["samples"]
        }
        self.assertEqual(
            by_metric[
                (metrics_mod.METRIC_KNOWLEDGE_SEARCH_FAILED, "global:knowledge")
            ],
            1,
        )
        self.assertAlmostEqual(
            by_metric[(metrics_mod.METRIC_FIRST_TOKEN_LATENCY_MS, "agent:a1")],
            4200.0,
        )
        self.assertEqual(snapshot["thresholds"]["concurrency_warn_ratio"], 0.8)

    def test_collect_marks_unavailable_when_collector_fails(self) -> None:
        async def boom():
            raise RuntimeError("slot snapshot boom")

        with patch.object(
            metrics_mod.signals,
            "redis_available",
            new=AsyncMock(return_value=True),
        ), patch.object(
            metrics_mod, "_slot_concurrency_samples", new=boom
        ):
            snapshot = asyncio.run(metrics_mod.collect())
        self.assertFalse(snapshot["data_available"])


# ── 告警状态 ──────────────────────────────────────────────────────

class AlertStoreTests(_Base):
    def test_lifecycle_open_resolve(self) -> None:
        rule = {
            "rule_id": "tool_call_failed",
            "name": "工具调用失败",
            "metric": "tool_call_failed",
            "severity": "critical",
            "threshold": 1,
            "op": ">=",
        }

        async def run():
            alert = await store_mod.open_or_update(
                "tool_call_failed:agent:a1",
                rule=rule,
                scope="agent:a1",
                value=1,
                message="工具失败",
            )
            active = await store_mod.list_active()
            resolved = await store_mod.resolve("tool_call_failed:agent:a1")
            history = await store_mod.list_history(limit=10)
            return alert, active, resolved, history

        alert, active, resolved, history = asyncio.run(run())
        self.assertEqual(alert["status"], store_mod.STATUS_ACTIVE)
        self.assertEqual(alert["agent_code"], "a1")
        self.assertEqual(len(active), 1)
        self.assertEqual(resolved["status"], store_mod.STATUS_RESOLVED)
        self.assertEqual(history["total"], 1)
        self.assertEqual(asyncio.run(store_mod.list_active()), [])

    def test_list_history_filters(self) -> None:
        async def run():
            specs = (
                ("tool_call_failed:agent:a1", "tool_call_failed", "tool_call_failed",
                 "agent:a1", "critical", "客服助手"),
                ("first_token_slow:agent:a1", "first_token_slow",
                 "first_token_latency_ms", "agent:a1", "warning", "客服助手"),
                ("tool_call_failed:agent:b2", "tool_call_failed",
                 "tool_call_failed", "agent:b2", "critical", "财务助手"),
            )
            for fp, rid, metric, scope, severity, agent_name in specs:
                await store_mod.open_or_update(
                    fp,
                    rule={"rule_id": rid, "name": rid, "metric": metric,
                          "severity": severity, "threshold": 1, "op": ">="},
                    scope=scope,
                    value=1,
                    message="hit",
                    agent_name=agent_name,
                )
            return {
                "by_metric": await store_mod.list_history(metric="tool_call_failed"),
                "by_scope": await store_mod.list_history(scope="a1"),
                "by_scope_ci": await store_mod.list_history(scope="AGENT:A1"),
                "by_severity": await store_mod.list_history(severity="warning"),
                "by_rule": await store_mod.list_history(rule_id="tool_call_failed"),
                "by_fp": await store_mod.list_history(
                    fingerprint="tool_call_failed:agent:b2"
                ),
                "by_agent_code": await store_mod.list_history(agent_code="a1"),
                "by_agent_name": await store_mod.list_history(agent_name="客服"),
                "by_agent_empty": await store_mod.list_history(agent_code="a1", agent_name="财务"),
                "combined": await store_mod.list_history(
                    metric="tool_call_failed", scope="agent:a1", severity="critical"
                ),
                "paged": await store_mod.list_history(
                    metric="tool_call_failed", limit=1, offset=1
                ),
            }

        res = asyncio.run(run())
        self.assertEqual(res["by_metric"]["total"], 2)
        self.assertEqual(res["by_scope"]["total"], 2)
        self.assertEqual(res["by_scope_ci"]["total"], 2)
        self.assertEqual(res["by_severity"]["total"], 1)
        self.assertEqual(res["by_rule"]["total"], 2)
        self.assertEqual(res["by_fp"]["total"], 1)
        self.assertEqual(res["by_agent_code"]["total"], 2)
        self.assertEqual(res["by_agent_name"]["total"], 2)
        self.assertEqual(res["by_agent_empty"]["total"], 0)
        self.assertEqual(res["combined"]["total"], 1)
        self.assertEqual(res["combined"]["items"][0]["scope"], "agent:a1")
        self.assertEqual(res["combined"]["items"][0]["agent_code"], "a1")
        self.assertEqual(res["combined"]["items"][0]["agent_name"], "客服助手")
        self.assertEqual(res["paged"]["total"], 2)
        self.assertEqual(len(res["paged"]["items"]), 1)

    def test_repeat_hit_updates_same_alert(self) -> None:
        rule = {
            "rule_id": "loop_max_reached",
            "name": "达到最大 loop",
            "metric": "loop_exceeded",
            "severity": "critical",
            "threshold": 1,
            "op": ">=",
        }

        async def run():
            first = await store_mod.open_or_update(
                "loop_max_reached:agent:a1",
                rule=rule,
                scope="agent:a1",
                value=1,
                message="m1",
            )
            second = await store_mod.open_or_update(
                "loop_max_reached:agent:a1",
                rule=rule,
                scope="agent:a1",
                value=2,
                message="m2",
            )
            return first, second, await store_mod.list_active()

        first, second, active = asyncio.run(run())
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(second["value"], 2)
        self.assertNotIn("occurrences", second)
        self.assertEqual(len(active), 1)


# ── 通知 ──────────────────────────────────────────────────────────

class NotifierTests(_Base):
    def test_payload_only_contains_whitelist(self) -> None:
        payload = notifier_mod.build_payload(
            "alert.fired",
            {
                "fingerprint": "fp",
                "rule_id": "tool_call_failed",
                "message": "x" * 800,
                "user_id": "secret",
                "detail": {"user": "secret"},
            },
        )
        self.assertEqual(payload["event"], "alert.fired")
        self.assertNotIn("user_id", payload["alert"])
        self.assertNotIn("detail", payload["alert"])
        self.assertLessEqual(len(payload["alert"]["message"]), 501)

    def test_no_webhook_returns_false(self) -> None:
        result = asyncio.run(
            notifier_mod.notify(
                "alert.fired",
                {"fingerprint": "fp1", "rule_id": "r"},
                settings=AlertingSettings(webhook_url=""),
            )
        )
        self.assertFalse(result)

    def test_webhook_send_success(self) -> None:
        sent: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            import json

            sent.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"ok": True})

        result = asyncio.run(
            notifier_mod.notify(
                "alert.fired",
                {"fingerprint": "fp2", "rule_id": "r"},
                settings=AlertingSettings(webhook_url="http://hook.local/alert"),
                transport=httpx.MockTransport(handler),
            )
        )
        self.assertTrue(result)
        self.assertEqual(sent[0]["event"], "alert.fired")

    def test_resolved_notification_is_not_deduped(self) -> None:
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            import json

            calls.append(json.loads(request.content.decode("utf-8"))["event"])
            return httpx.Response(200, json={"ok": True})

        async def run():
            settings = AlertingSettings(webhook_url="http://hook.local/alert")
            transport = httpx.MockTransport(handler)
            alert = {"fingerprint": "fp3", "rule_id": "r"}
            first = await notifier_mod.notify(
                "alert.fired", alert, settings=settings, transport=transport
            )
            second = await notifier_mod.notify(
                "alert.resolved", alert, settings=settings, transport=transport
            )
            return first, second

        first, second = asyncio.run(run())
        self.assertTrue(first)
        self.assertTrue(second)
        self.assertEqual(calls, ["alert.fired", "alert.resolved"])


# ── 评估状态机 ────────────────────────────────────────────────────

def _rule(**overrides) -> dict:
    rule = {
        "rule_id": "concurrency_near_limit",
        "name": "即将达到并发上限",
        "scope": "global",
        "agent_code": "",
        "metric": "concurrency_utilization",
        "op": ">=",
        "threshold": 0.8,
        "severity": "warning",
        "enabled": True,
        "description": "",
    }
    rule.update(overrides)
    return rule


def _sample(value, *, scope="agent-1", metric="concurrency_utilization") -> dict:
    return {
        "metric": metric,
        "scope": scope,
        "value": value,
        "limit": 10,
        "running": 9,
        "detail": {"dimension": "owner"},
    }


class EvaluatorTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.evaluator = AlertEvaluator()

    def _run(self, samples, *, rules=None, available=True, dry_run=False):
        snapshot = {
            "data_available": available,
            "samples": samples,
            "generated_at": "2026-12-23T10:00:00+0800",
        }
        versioned = {"version": 1, "rules": rules or [_rule()]}
        notified: list[dict] = []

        async def fake_notify(event, alert, **_kwargs):
            notified.append({"event": event, "alert": alert})
            return True

        async def fake_agent_name(code):
            return {"agent-1": "智能体A", "a1": "智能体A"}.get(code, "")

        with patch.object(
            metrics_mod, "collect", new=AsyncMock(return_value=snapshot)
        ), patch.object(
            rules_mod,
            "load_rules_versioned",
            new=AsyncMock(return_value=versioned),
        ), patch.object(
            notifier_mod, "notify", new=AsyncMock(side_effect=fake_notify)
        ), patch.object(
            evaluator_mod,
            "resolve_agent_name",
            new=AsyncMock(side_effect=fake_agent_name),
        ):
            result = asyncio.run(
                self.evaluator.evaluate_once(dry_run=dry_run)
            )
        return result, notified

    def test_first_hit_fires_immediately(self) -> None:
        result, notified = self._run([_sample(0.9)])
        self.assertEqual(len(result["fired"]), 1)
        alert = result["fired"][0]
        self.assertEqual(alert["rule_id"], "concurrency_near_limit")
        self.assertEqual(alert["agent_code"], "agent-1")
        self.assertEqual(alert["agent_name"], "智能体A")
        self.assertNotIn("occurrences", alert)
        self.assertEqual(notified[0]["event"], "alert.fired")

    def test_repeat_hits_notify_without_cooldown(self) -> None:
        first, notified_first = self._run([_sample(0.9)])
        second, notified_second = self._run([_sample(0.9)])
        self.assertEqual(len(first["fired"]), 1)
        self.assertEqual(len(second["fired"]), 1)
        self.assertEqual(notified_first[0]["event"], "alert.fired")
        self.assertEqual(notified_second[0]["event"], "alert.fired")
        self.assertEqual(len(asyncio.run(store_mod.list_active())), 1)

    def test_below_threshold_does_not_fire(self) -> None:
        result, notified = self._run([_sample(0.5)])
        self.assertEqual(result["fired"], [])
        self.assertEqual(notified, [])

    def test_metric_unavailable_neither_fires_nor_resolves(self) -> None:
        result, _ = self._run([_sample(None)])
        self.assertEqual(result["fired"], [])
        self.assertEqual(asyncio.run(store_mod.list_active()), [])

    def test_recovery_resolves_and_notifies(self) -> None:
        self._run([_sample(0.9)])
        result, notified = self._run([_sample(0.1)])
        self.assertEqual(len(result["resolved"]), 1)
        self.assertEqual(notified[-1]["event"], "alert.resolved")
        self.assertEqual(asyncio.run(store_mod.list_active()), [])

    def test_disabled_agent_exception_does_not_fire(self) -> None:
        rules = [
            _rule(),
            _rule(
                scope="agent",
                agent_code="agent-1",
                enabled=False,
            ),
        ]
        result, _ = self._run([_sample(0.95)], rules=rules)
        self.assertEqual(result["fired"], [])

    def test_agent_exception_threshold_applies(self) -> None:
        rules = [
            _rule(),
            _rule(scope="agent", agent_code="agent-1", threshold=0.95),
        ]
        result, _ = self._run([_sample(0.9)], rules=rules)
        self.assertEqual(result["fired"], [])

    def test_dry_run_writes_no_state(self) -> None:
        result, notified = self._run([_sample(0.9)], dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertEqual(len(result["fired"]), 1)
        self.assertEqual(notified, [])
        self.assertEqual(asyncio.run(store_mod.list_active()), [])

    def test_data_unavailable_keeps_open_alerts(self) -> None:
        self._run([_sample(0.9)])
        result, _ = self._run([], available=False)
        self.assertEqual(result["resolved"], [])
        self.assertEqual(len(asyncio.run(store_mod.list_active())), 1)

    def test_stale_open_alert_auto_resolves(self) -> None:
        self._run([_sample(0.9)])
        result, _ = self._run([])
        self.assertEqual(len(result["resolved"]), 1)
        self.assertEqual(asyncio.run(store_mod.list_active()), [])


if __name__ == "__main__":
    unittest.main()
