"""预警告警 HTTP 契约测试：权限、规则 CRUD、版本冲突与试跑。"""

from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOCOMADP_STORAGE_BACKEND", "memory")

from identity_support import install_test_identity  # noqa: E402

from bocomadp.alerting import signals as signals_mod  # noqa: E402
from bocomadp.alerting import store as store_mod  # noqa: E402
from bocomadp.products.store import reset_product_repository  # noqa: E402
from bocomadp.routers import alerts as alerts_router_mod  # noqa: E402


def _app():
    from fastapi import FastAPI

    app = FastAPI()
    install_test_identity(app)
    app.include_router(alerts_router_mod.router)
    return app


def _call(
    method: str,
    path: str,
    *,
    json_body=None,
    params: dict | None = None,
    user: str = "admin",
    operator: bool = True,
):
    import httpx

    async def run():
        transport = httpx.ASGITransport(app=_app())
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            return await client.request(
                method,
                path,
                json=json_body,
                params=params,
                headers={"X-User-ID": user},
            )

    if not operator:
        return asyncio.run(run())
    with patch.object(
        alerts_router_mod,
        "require_operator",
        new=AsyncMock(return_value="operator"),
    ):
        return asyncio.run(run())


class AlertsApiTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_product_repository()
        signals_mod.reset_local()
        store_mod.reset_fallback()

    def test_rules_list_returns_version_and_metrics(self) -> None:
        resp = _call("GET", "/api/alerts/rules")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["version"], 1)
        self.assertIn("concurrency_utilization", data["available_metrics"])
        self.assertEqual(len(data["rules"]), 9)

    def test_create_rule_201_then_duplicate_409(self) -> None:
        payload = {
            "rule_id": "custom_tool_failure",
            "metric": "tool_call_failed",
            "op": ">=",
            "threshold": 3,
            "severity": "critical",
        }
        created = _call("POST", "/api/alerts/rules", json_body=payload)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["data"]["rule"]["threshold"], 3)
        duplicate = _call("POST", "/api/alerts/rules", json_body=payload)
        self.assertEqual(duplicate.status_code, 409)

    def test_create_rule_rejects_unknown_metric(self) -> None:
        resp = _call(
            "POST",
            "/api/alerts/rules",
            json_body={
                "rule_id": "bad",
                "metric": "not_exists",
                "threshold": 1,
            },
        )
        self.assertEqual(resp.status_code, 422)

    def test_patch_identity_field_rejected_and_missing_rule_404(self) -> None:
        rules = _call("GET", "/api/alerts/rules").json()["data"]
        version = rules["version"]
        illegal = _call(
            "PATCH",
            "/api/alerts/rules/tool_call_failed",
            json_body={"metric": "loop_exceeded"},
            params={"expected_version": version},
        )
        self.assertEqual(illegal.status_code, 422)
        missing = _call(
            "PATCH",
            "/api/alerts/rules/not_exists",
            json_body={"threshold": 2},
            params={"expected_version": version},
        )
        self.assertEqual(missing.status_code, 404)

    def test_patch_updates_threshold_and_bumps_version(self) -> None:
        version = _call("GET", "/api/alerts/rules").json()["data"]["version"]
        resp = _call(
            "PATCH",
            "/api/alerts/rules/first_token_slow",
            json_body={"threshold": 5000},
            params={"expected_version": version},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["rule"]["threshold"], 5000)
        self.assertEqual(data["version"], version + 1)

    def test_put_requires_expected_version_and_detects_conflict(self) -> None:
        version = _call("GET", "/api/alerts/rules").json()["data"]["version"]
        rules = _call("GET", "/api/alerts/rules").json()["data"]["rules"]
        missing_version = _call(
            "PUT", "/api/alerts/rules", json_body={"rules": rules}
        )
        self.assertEqual(missing_version.status_code, 422)
        ok = _call(
            "PUT",
            "/api/alerts/rules",
            json_body={"rules": rules, "expected_version": version},
        )
        self.assertEqual(ok.status_code, 200)
        conflict = _call(
            "PUT",
            "/api/alerts/rules",
            json_body={"rules": rules, "expected_version": version},
        )
        self.assertEqual(conflict.status_code, 409)

    def test_delete_rule_and_reset(self) -> None:
        version = _call("GET", "/api/alerts/rules").json()["data"]["version"]
        deleted = _call(
            "DELETE",
            "/api/alerts/rules/tool_call_failed",
            params={"expected_version": version},
        )
        self.assertEqual(deleted.status_code, 200)
        remaining = {
            rule["rule_id"]
            for rule in deleted.json()["data"]["rules"]
        }
        self.assertNotIn("tool_call_failed", remaining)
        reset = _call(
            "POST",
            "/api/alerts/rules/reset",
            params={"expected_version": deleted.json()["data"]["version"]},
        )
        self.assertEqual(reset.status_code, 200)
        self.assertEqual(len(reset.json()["data"]["rules"]), 9)

    def test_rules_test_is_dry_run(self) -> None:
        resp = _call("POST", "/api/alerts/rules/test")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["fired"], [])

    def test_metrics_and_active_shape(self) -> None:
        metrics = _call("GET", "/api/alerts/metrics")
        self.assertEqual(metrics.status_code, 200)
        payload = metrics.json()["data"]
        self.assertIn("data_available", payload)
        self.assertIn("samples", payload)
        active = _call("GET", "/api/alerts/active")
        self.assertEqual(active.status_code, 200)
        self.assertEqual(active.json()["data"]["total"], 0)

    def test_ack_and_mute_missing_alert_404(self) -> None:
        ack = _call("POST", "/api/alerts/not-exists/ack")
        self.assertEqual(ack.status_code, 404)
        mute = _call(
            "POST", "/api/alerts/not-exists/mute", json_body={"minutes": 30}
        )
        self.assertEqual(mute.status_code, 404)

    def test_history_supports_multi_dimension_filters(self) -> None:
        import asyncio

        from bocomadp.alerting import store as store_mod

        async def seed():
            for fp, rid, metric, scope, severity in (
                ("tool_call_failed:agent:a1", "tool_call_failed",
                 "tool_call_failed", "agent:a1", "critical"),
                ("first_token_slow:agent:a1", "first_token_slow",
                 "first_token_latency_ms", "agent:a1", "warning"),
                ("tool_call_failed:agent:b2", "tool_call_failed",
                 "tool_call_failed", "agent:b2", "critical"),
            ):
                await store_mod.open_or_update(
                    fp,
                    rule={"rule_id": rid, "name": rid, "metric": metric,
                          "severity": severity, "threshold": 1, "op": ">="},
                    scope=scope, value=1, message="hit", occurrences=1,
                )

        asyncio.run(seed())
        resp = _call(
            "GET", "/api/alerts/history",
            params={"metric": "tool_call_failed", "scope": "agent:a1",
                    "severity": "critical", "rule_id": "tool_call_failed"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["fingerprint"],
                         "tool_call_failed:agent:a1")

        fp_only = _call(
            "GET", "/api/alerts/history",
            params={"fingerprint": "first_token_slow:agent:a1"},
        )
        self.assertEqual(fp_only.json()["data"]["total"], 1)

    def test_requires_operator_permission(self) -> None:
        resp = _call("GET", "/api/alerts/active", user="normal-user", operator=False)
        self.assertEqual(resp.status_code, 403)

    def test_requires_authentication(self) -> None:
        import httpx

        async def run():
            transport = httpx.ASGITransport(app=_app())
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                return await client.get("/api/alerts/active")

        resp = asyncio.run(run())
        self.assertEqual(resp.status_code, 401)


if __name__ == "__main__":
    unittest.main()
