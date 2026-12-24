"""平台发布审核、审批人与可见性契约测试。"""

from __future__ import annotations

import asyncio
import os
import unittest
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi import FastAPI
from identity_support import install_test_identity

from bocomadp.products import identity as product_identity
from bocomadp.products import market as product_market
from bocomadp.products.orchestration import OrchestrationError
from bocomadp.products.store import InMemoryProductRepository
from bocomadp.storage import InMemoryRepository
from bocomadp.routers import agent as agent_routes
from bocomadp.versions import AgentVersionService
from bocomadp.sdk.manage_client import ManageClientError


class _FakeAgentService:
    def __init__(self) -> None:
        self.agents: dict[str, dict[str, Any]] = {}
        self.deleted: list[str] = []
        self.copied: list[tuple[str, str, str | None]] = []

    def seed(self, agent_code: str, *, owner: str = "alice", **extra: Any) -> None:
        self.agents[agent_code] = {
            "agent_code": agent_code,
            "name": extra.pop("name", "测试助手"),
            "description": extra.pop("description", "助手描述"),
            "created_by": owner,
            **extra,
        }

    async def list_agents(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        keyword: str | None = None,
        owner: str | None = None,
    ) -> dict[str, Any]:
        items = list(self.agents.values())
        if keyword:
            items = [i for i in items if keyword in str(i.get("name", ""))]
        if owner is not None:
            items = [i for i in items if i.get("created_by") == owner]
        return {"items": [dict(i) for i in items[offset:offset + limit]],
                "total": len(items)}

    async def get_agent(self, agent_code: str) -> dict[str, Any]:
        if agent_code not in self.agents:
            raise ManageClientError(404, "agent_not_found")
        return dict(self.agents[agent_code])

    async def copy_agent(
        self,
        source_agent_code: str,
        new_agent_code: str,
        overrides: dict[str, Any] | None = None,
        *,
        operator: str | None = None,
    ) -> dict[str, Any]:
        if source_agent_code not in self.agents:
            raise ManageClientError(404, "agent_not_found")
        if new_agent_code in self.agents:
            raise ManageClientError(409, "duplicate agent_code")
        source = self.agents[source_agent_code]
        copyable = (
            "name", "agent_type", "description", "system_prompt",
            "model_name", "scene_code", "local_tools", "config_json",
            "hitl", "status", "version", "is_default", "sort_order",
        )
        payload = {key: source[key] for key in copyable if key in source}
        if overrides:
            payload.update(overrides)
        payload["agent_code"] = new_agent_code
        payload["created_by"] = operator or ""
        self.agents[new_agent_code] = payload
        self.copied.append((source_agent_code, new_agent_code, operator))
        return dict(payload)

    async def create_agent(
        self,
        agent_code: str,
        payload: dict[str, Any],
        *,
        operator: str | None = None,
    ) -> dict[str, Any]:
        if agent_code in self.agents:
            raise ManageClientError(409, "duplicate agent_code")
        record = {"agent_code": agent_code, **payload, "created_by": operator or ""}
        self.agents[agent_code] = record
        return dict(record)

    async def delete_agent(self, agent_code: str) -> None:
        self.deleted.append(agent_code)
        self.agents.pop(agent_code, None)


class _FakeOrchestrationService:
    def __init__(self, agent_service: _FakeAgentService) -> None:
        self.agent_service = agent_service
        self.intents: dict[str, dict[str, Any]] = {}
        self.deleted_intents: list[str] = []
        self.counter = 0

    def seed(
        self,
        intent_type: str,
        *,
        name: str = "编排应用",
        pattern_type: str = "PIPELINE_SEQUENTIAL",
        sub_agent_names: list[str] | None = None,
        agent: str | None = None,
        max_rounds: int | None = None,
        category: str = "",
        description: str = "编排描述",
    ) -> None:
        subs = list(sub_agent_names or [])
        main = agent or (subs[0] if subs else "")
        self.intents[intent_type] = {
            "intent_type": intent_type,
            "name": name,
            "category": category,
            "description": description,
            "typical_questions": ["触发问法"],
            "pattern_type": pattern_type,
            "sub_agent_names": subs,
            "participants": [
                {
                    "agent_code": code,
                    "name": self.agent_service.agents.get(code, {}).get("name", code),
                    "description": "",
                }
                for code in subs
            ],
            "max_rounds": max_rounds,
            "agent": main,
            "main_agent": {
                "agent_code": main,
                "name": self.agent_service.agents.get(main, {}).get("name", main),
                "description": "",
            }
            if main
            else None,
            "status": 1,
            "sort_order": 0,
        }

    async def get_orchestration(
        self, intent_type: str, *, operator: str | None = None, include_all: bool = False
    ) -> dict[str, Any]:
        if intent_type not in self.intents:
            raise OrchestrationError(f"编排不存在：{intent_type}", status_code=404)
        return dict(self.intents[intent_type])

    async def owner_of(self, intent_type: str) -> str:
        return str(self.intents.get(intent_type, {}).get("created_by") or "")

    async def member_index(self) -> dict[str, list[str]]:
        index: dict[str, list[str]] = {}
        for item in self.intents.values():
            codes = list(item.get("sub_agent_names") or [])
            if item.get("agent"):
                codes.append(item["agent"])
            for code in codes:
                index.setdefault(code, [])
                if item["intent_type"] not in index[code]:
                    index[code].append(item["intent_type"])
        return index

    async def find_agent_references(self, agent_code: str) -> list[dict[str, Any]]:
        refs = []
        for item in self.intents.values():
            codes = list(item.get("sub_agent_names") or [])
            if item.get("agent"):
                codes.append(item["agent"])
            if agent_code in codes:
                refs.append({
                    "intent_type": item["intent_type"],
                    "name": item.get("name", ""),
                })
        return refs

    async def create_orchestration(
        self, payload: dict[str, Any], *, operator: str | None = None
    ) -> dict[str, Any]:
        self.counter += 1
        intent_type = f"ORCH.NEW{self.counter}"
        self.seed(
            intent_type,
            name=payload["name"],
            pattern_type=payload["pattern_type"],
            sub_agent_names=payload["sub_agent_names"],
            agent=payload.get("agent"),
            max_rounds=payload.get("max_rounds"),
            category=payload.get("category", ""),
            description=payload.get("description", ""),
        )
        self.intents[intent_type]["scene_code"] = payload.get("scene_code", "")
        return dict(self.intents[intent_type])

    async def delete_orchestration(self, intent_type: str) -> None:
        self.deleted_intents.append(intent_type)
        self.intents.pop(intent_type, None)


PUBLISH_BODY = {
    "department": "金融科技部",
    "system_name": "智能体平台",
    "tag": "智慧办公",
    "description": "用于市场发布",
    "user_name": "Alice",
}


class TestMarketReviewFlow(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = InMemoryProductRepository()
        self.sdk = _FakeAgentService()
        self.orchestrations = _FakeOrchestrationService(self.sdk)
        self.version_repo = InMemoryRepository()

        version_client = MagicMock()
        version_client.get_agent = AsyncMock(
            side_effect=lambda code: {
                "item": {
                    "agentCode": code,
                    "agentName": code,
                    "agentId": "20261202120000" + "a" * 18,
                }
            }
        )
        version_client.export_agents = AsyncMock(
            side_effect=lambda codes: {
                "agents": [{"agent_code": code} for code in codes]
            }
        )
        version_service = AgentVersionService(version_client, self.version_repo)

        self._patches = [
            patch.object(product_market, "get_product_repository", return_value=self.repo),
            patch.object(product_identity, "get_product_repository", return_value=self.repo),
            patch(
                "bocomadp.products.store.get_product_repository",
                return_value=self.repo,
            ),
            patch(
                "bocomadp.adapters.bocomagent.concurrency.concurrency_config._redis",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch.object(product_market, "_service", return_value=self.sdk),
            patch.object(
                product_market,
                "_orchestration_service",
                return_value=self.orchestrations,
            ),
            patch.object(agent_routes, "_service", return_value=self.sdk),
            patch.object(
                agent_routes,
                "_orchestration_service",
                return_value=self.orchestrations,
            ),
            patch.object(
                product_market,
                "_version_repository",
                return_value=self.version_repo,
            ),
            patch.object(
                product_market,
                "_version_service",
                return_value=version_service,
            ),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()

    def _app(self) -> FastAPI:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(product_identity.router)
        app.include_router(product_market.router)
        app.include_router(agent_routes.router)
        return app

    def _call(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = {"X-User-ID": "alice", **(kwargs.pop("headers", {}) or {})}
        kwargs["headers"] = headers

        async def run() -> httpx.Response:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self._app()),
                base_url="http://test",
            ) as client:
                return await client.request(method, path, **kwargs)

        return asyncio.run(run())

    def _publish(self, code: str, user: str = "alice") -> httpx.Response:
        return self._call(
            "POST",
            f"/api/agent/market/{code}/publish",
            headers={"X-User-ID": user},
            json=PUBLISH_BODY,
        )

    def _publish_and_approve(self, code: str) -> None:
        self.sdk.seed(code)
        self.assertEqual(self._publish(code).status_code, 200)
        response = self._call(
            "POST",
            f"/api/agent/market/reviews/{code}/approve",
            headers={"X-User-ID": "admin"},
            params={"review_type": "publish"},
        )
        self.assertEqual(response.status_code, 200)

    def test_builtin_agent_cannot_be_published(self) -> None:
        self.sdk.seed("_agent-creator", owner="alice")
        response = self._publish("_agent-creator")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            asyncio.run(self.repo.list("market_agents")), []
        )
        self.assertEqual(
            asyncio.run(self.repo.list("market_reviews")), []
        )

    def test_unauthenticated_request_returns_401(self) -> None:
        response = self._call(
            "GET", "/api/agent/market", headers={"X-User-ID": ""}
        )
        self.assertEqual(response.status_code, 401)

    def test_empty_market_and_template_lists_return_200(self) -> None:
        market = self._call("GET", "/api/agent/market")
        self.assertEqual(market.status_code, 200)
        self.assertEqual(market.json(), {"items": [], "total": 0})

        templates = self._call("GET", "/api/agent/template/agents")
        self.assertEqual(templates.status_code, 200)
        self.assertEqual(templates.json(), {"agents": [], "total": 0})

        categories = self._call("GET", "/api/agent/template/categories")
        self.assertEqual(categories.status_code, 200)
        self.assertEqual(categories.json()["categories"], [])

        reviews = self._call(
            "GET",
            "/api/agent/market/reviews",
            headers={"X-User-ID": "admin"},
        )
        self.assertEqual(reviews.status_code, 200)
        self.assertEqual(reviews.json()["reviews"], [])
        self.assertEqual(reviews.json()["total"], 0)

    def test_my_role_and_reviewer_management(self) -> None:
        admin = {"X-User-ID": "admin"}
        alice = {"X-User-ID": "alice"}

        role = self._call("GET", "/api/agent/market/my-role", headers=admin).json()
        self.assertEqual(role["role"], "admin")
        self.assertCountEqual(role["roles"], ["admin", "reviewer"])
        role = self._call("GET", "/api/agent/market/my-role", headers=alice).json()
        self.assertEqual(role["role"], "user")
        self.assertEqual(role["roles"], ["user"])

        self.assertEqual(
            self._call("GET", "/api/agent/market/reviewers", headers=alice).status_code,
            403,
        )
        listing = self._call("GET", "/api/agent/market/reviewers", headers=admin)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["reviewers"], [{"user_id": "admin"}])

        updated = self._call(
            "PUT",
            "/api/agent/market/reviewers",
            headers=admin,
            json={"user_ids": ["admin", "bob"]},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["total"], 2)
        self.assertEqual(
            self._call(
                "PUT",
                "/api/agent/market/reviewers",
                headers=admin,
                json={"user_ids": []},
            ).status_code,
            409,
        )
        self.assertEqual(
            self._call(
                "DELETE", "/api/agent/market/reviewers/bob", headers=admin
            ).status_code,
            200,
        )
        self.assertEqual(
            self._call(
                "DELETE", "/api/agent/market/reviewers/admin", headers=admin
            ).status_code,
            409,
        )
        self.assertEqual(
            self._call(
                "DELETE", "/api/agent/market/reviewers/nobody", headers=admin
            ).status_code,
            404,
        )

    def test_featured_curation_flow(self) -> None:
        admin = {"X-User-ID": "admin"}
        self._publish_and_approve("featured_agent")

        # 未发布的目标不能上架精品
        self.sdk.seed("draft_agent")
        self.assertEqual(
            self._call(
                "POST", "/api/agent/market/draft_agent/feature", headers=admin
            ).status_code,
            409,
        )
        # 已发布目标上架精品
        response = self._call(
            "POST", "/api/agent/market/featured_agent/feature", headers=admin
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["featured"])
        featured = self._call("GET", "/api/agent/market/featured").json()
        self.assertEqual(featured["total"], 1)
        self.assertEqual(featured["items"][0]["agent_code"], "featured_agent")
        # 下架精品
        response = self._call(
            "DELETE", "/api/agent/market/featured_agent/feature", headers=admin
        )
        self.assertEqual(response.json()["featured"], False)
        self.assertEqual(
            self._call("GET", "/api/agent/market/featured").json()["total"], 0
        )

    def test_feature_requires_curator(self) -> None:
        self._publish_and_approve("some_agent")
        # alice 默认无 curator 角色
        self.assertEqual(
            self._call(
                "POST",
                "/api/agent/market/some_agent/feature",
                headers={"X-User-ID": "alice"},
            ).status_code,
            403,
        )

    def test_republish_keeps_featured_flag(self) -> None:
        admin = {"X-User-ID": "admin"}
        self._publish_and_approve("keep_featured")
        self._call(
            "POST", "/api/agent/market/keep_featured/feature", headers=admin
        )
        self.assertEqual(self._publish("keep_featured").status_code, 200)
        self.assertEqual(
            self._call(
                "POST",
                "/api/agent/market/reviews/keep_featured/approve",
                headers=admin,
                params={"review_type": "publish"},
            ).status_code,
            200,
        )
        featured = self._call("GET", "/api/agent/market/featured").json()
        self.assertEqual(featured["total"], 1)
        self.assertEqual(featured["items"][0]["agent_code"], "keep_featured")

    def test_publish_requires_owner_and_complete_profile(self) -> None:
        self.sdk.seed("leave_assistant", owner="alice")

        forbidden = self._publish("leave_assistant", user="bob")
        self.assertEqual(forbidden.status_code, 403)

        incomplete = self._call(
            "POST",
            "/api/agent/market/leave_assistant/publish",
            headers={"X-User-ID": "alice"},
            json={**PUBLISH_BODY, "tag": "  "},
        )
        self.assertEqual(incomplete.status_code, 422)

        ok = self._publish("leave_assistant")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["status"], "reviewing")

        market = self._call("GET", "/api/agent/market")
        self.assertEqual(market.json()["total"], 0)
        market_all = self._call("GET", "/api/agent/market", params={"status": "all"})
        self.assertEqual(market_all.json()["total"], 1)

    def test_production_disables_developer_publish_submission(self) -> None:
        self.sdk.seed("workbench_agent", owner="alice")
        with patch.dict(os.environ, {"ENV": "prd"}):
            response = self._publish("workbench_agent")
        self.assertEqual(response.status_code, 403)
        self.assertIn("导入审批", response.json()["detail"])

        self.assertEqual(self._publish("workbench_agent").status_code, 200)

    def test_approve_publishes_and_only_reviewer_can_operate(self) -> None:
        self.sdk.seed("qa_agent", owner="alice")
        self.assertEqual(self._publish("qa_agent").status_code, 200)

        alice = {"X-User-ID": "alice"}
        admin = {"X-User-ID": "admin"}
        self.assertEqual(
            self._call("GET", "/api/agent/market/reviews", headers=alice).status_code,
            403,
        )
        self.assertEqual(
            self._call(
                "POST",
                "/api/agent/market/reviews/qa_agent/approve",
                headers=alice,
            ).status_code,
            403,
        )

        reviews = self._call("GET", "/api/agent/market/reviews", headers=admin).json()
        self.assertEqual(reviews["total"], 1)
        self.assertEqual(reviews["status_counts"]["pending"], 1)
        self.assertEqual(reviews["reviews"][0]["name"], "测试助手")
        self.assertEqual(reviews["reviews"][0]["department"], "金融科技部")

        detail = self._call(
            "GET", "/api/agent/market/reviews/qa_agent", headers=admin
        ).json()
        self.assertEqual(detail["review_type"], "publish")
        self.assertEqual(detail["applicant"], "Alice")

        approved = self._call(
            "POST",
            "/api/agent/market/reviews/qa_agent/approve",
            headers=admin,
            params={"review_type": "publish"},
            json={"reason": "同意上架"},
        )
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(approved.json()["status"], "approved")
        self.assertEqual(self.sdk.deleted, [])
        self.assertIn("qa_agent", self.sdk.agents)

        market = self._call("GET", "/api/agent/market").json()
        self.assertEqual(market["total"], 1)
        self.assertEqual(market["items"][0]["agent_code"], "qa_agent")

        limits = asyncio.run(
            self.repo.list(
                "concurrency_limits", filters={"target_code": "qa_agent"}
            )
        )
        self.assertEqual(len(limits), 1)
        self.assertEqual(limits[0]["payload"]["containers"], 1)

        again = self._call(
            "POST",
            "/api/agent/market/reviews/qa_agent/approve",
            headers=admin,
        )
        self.assertEqual(again.status_code, 409)

        agent = self._call("GET", "/platform/agents/qa_agent").json()
        self.assertEqual(agent["publish_status"], "approved")
        self.assertEqual(agent["publish_info"]["department"], "金融科技部")
        self.assertEqual(agent["publish_info"]["description"], "用于市场发布")
        listing = self._call("GET", "/platform/agents").json()
        self.assertEqual(listing["items"][0]["publish_status"], "approved")

    def test_reject_requires_reason_and_resubmit_reuses_review(self) -> None:
        self.sdk.seed("reject_agent", owner="alice")
        self.assertEqual(self._publish("reject_agent").status_code, 200)
        admin = {"X-User-ID": "admin"}

        no_reason = self._call(
            "POST",
            "/api/agent/market/reviews/reject_agent/reject",
            headers=admin,
            json={"reason": " "},
        )
        self.assertEqual(no_reason.status_code, 422)

        rejected = self._call(
            "POST",
            "/api/agent/market/reviews/reject_agent/reject",
            headers=admin,
            params={"review_type": "publish"},
            json={"reason": "资料不完整"},
        )
        self.assertEqual(rejected.status_code, 200)
        detail = self._call(
            "GET",
            "/api/agent/market/reviews/reject_agent",
            params={"review_type": "publish"},
        ).json()
        self.assertEqual(detail["status"], "rejected")
        self.assertEqual(detail["reason"], "资料不完整")
        self.assertEqual(self._call("GET", "/api/agent/market").json()["total"], 0)
        agent = self._call("GET", "/platform/agents/reject_agent").json()
        self.assertEqual(agent["publish_status"], "rejected")
        self.assertEqual(agent["review_reason"], "资料不完整")

        self.assertEqual(self._publish("reject_agent").status_code, 200)
        records = asyncio.run(self.repo.list("market_reviews"))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["status"], "pending")
        self.assertEqual(self._call("GET", "/api/agent/market").json()["total"], 0)

    def test_published_delete_goes_through_approval(self) -> None:
        self._publish_and_approve("live_agent")
        alice = {"X-User-ID": "alice"}
        admin = {"X-User-ID": "admin"}

        deleted = self._call(
            "DELETE", "/platform/agents/live_agent", headers=alice
        )
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(self.sdk.deleted, [])
        lists = asyncio.run(self.repo.list("market_reviews"))
        delete_rows = [r for r in lists if r["review_type"] == "delete"]
        self.assertEqual(len(delete_rows), 1)
        self.assertEqual(delete_rows[0]["status"], "pending")

        self.assertEqual(
            self._call(
                "DELETE", "/platform/agents/live_agent", headers=alice
            ).status_code,
            204,
        )
        self.assertEqual(
            len([r for r in asyncio.run(self.repo.list("market_reviews"))
                 if r["review_type"] == "delete"]),
            1,
        )
        agent = self._call("GET", "/platform/agents/live_agent").json()
        self.assertEqual(agent["publish_status"], "approved")
        self.assertEqual(agent["delete_status"], "pending")

        rejected = self._call(
            "POST",
            "/api/agent/market/reviews/live_agent/reject",
            headers=admin,
            params={"review_type": "delete"},
            json={"reason": "业务仍在使用"},
        )
        self.assertEqual(rejected.status_code, 200)
        self.assertIn("live_agent", self.sdk.agents)
        self.assertNotIn(
            "delete_status",
            self._call("GET", "/platform/agents/live_agent").json(),
        )

    def test_publish_pending_delete_is_conflict(self) -> None:
        self.sdk.seed("pending_agent")
        self.assertEqual(self._publish("pending_agent").status_code, 200)
        response = self._call(
            "DELETE", "/platform/agents/pending_agent", headers={"X-User-ID": "alice"}
        )
        self.assertEqual(response.status_code, 409)

    def test_approve_delete_purges_agent_and_records(self) -> None:
        self._publish_and_approve("purge_agent")
        schedule = {
            "id": "schedule-1",
            "user_id": "alice",
            "agent_code": "purge_agent",
            "payload": {},
        }
        asyncio.run(self.repo.insert("schedules", schedule))
        self.assertEqual(
            self._call(
                "DELETE", "/platform/agents/purge_agent", headers={"X-User-ID": "alice"}
            ).status_code,
            204,
        )
        approved = self._call(
            "POST",
            "/api/agent/market/reviews/purge_agent/approve",
            headers={"X-User-ID": "admin"},
            params={"review_type": "delete"},
        )
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(self.sdk.deleted, ["purge_agent"])
        self.assertEqual(asyncio.run(self.repo.list("market_agents")), [])
        self.assertEqual(asyncio.run(self.repo.list("market_reviews")), [])
        self.assertEqual(asyncio.run(self.repo.list("schedules")), [])

    def test_unpublished_delete_is_direct(self) -> None:
        self.sdk.seed("plain_agent")
        response = self._call(
            "DELETE", "/platform/agents/plain_agent", headers={"X-User-ID": "alice"}
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.sdk.deleted, ["plain_agent"])

        missing = self._call("DELETE", "/platform/agents/missing_agent")
        self.assertEqual(missing.status_code, 404)

    def _collect(
        self, body: dict[str, Any], user: str = "admin"
    ) -> httpx.Response:
        return self._call(
            "POST", "/api/agent/template",
            headers={"X-User-ID": user}, json=body,
        )

    def _use_template(
        self, template_id: str, user: str = "bob"
    ) -> httpx.Response:
        return self._call(
            "POST", f"/api/agent/template/{template_id}/use",
            headers={"X-User-ID": user},
        )

    def test_template_collect_requires_reviewer_and_lists_cards(self) -> None:
        self.sdk.seed("tpl_agent", name="模板助手", description="模板智能体说明")
        body = {
            "template_type": "agent",
            "source_agent_code": "tpl_agent",
            "agent_codes": ["tpl_agent"],
            "name": "办公模板",
            "description": "模板说明",
            "category": "办公",
        }
        self.assertEqual(self._collect(body, user="alice").status_code, 403)
        created = self._collect(body)
        self.assertEqual(created.status_code, 201)
        data = created.json()
        self.assertEqual(data["template_type"], "agent")
        self.assertEqual(data["source_agent_code"], "tpl_agent")
        self.assertEqual(data["agent_codes"], ["tpl_agent"])
        self.assertEqual(self._collect(body).status_code, 409)

        listing = self._call(
            "GET", "/api/agent/template/agents", params={"category": "办公"}
        )
        self.assertEqual(listing.status_code, 200)
        payload = listing.json()
        self.assertEqual(payload["total"], 1)
        card = payload["agents"][0]
        self.assertEqual(card["name"], "办公模板")
        self.assertEqual(card["template_type"], "agent")
        self.assertEqual(card["data"]["name"], "办公模板")
        categories = self._call("GET", "/api/agent/template/categories").json()
        self.assertEqual(categories["categories"], ["办公"])

    def test_template_use_copies_single_agent_into_developer_space(self) -> None:
        self.sdk.seed(
            "tpl_agent",
            name="模板助手",
            description="说明",
            agent_type="NORMAL",
            scene_code="P_SRC_AGENT",
        )
        created = self._collect({
            "template_type": "agent",
            "source_agent_code": "tpl_agent",
            "agent_codes": ["tpl_agent"],
            "name": "办公模板",
        }).json()
        first = self._use_template(created["id"], user="bob")
        self.assertEqual(first.status_code, 200)
        data = first.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["template_type"], "agent")
        self.assertEqual(len(data["agents"]), 1)
        new_code = data["id"]
        self.assertTrue(new_code.startswith("unscoped_"))
        self.assertEqual(data["agent_code"], new_code)
        copied = self.sdk.agents[new_code]
        self.assertEqual(copied["name"], "模板助手-副本")
        self.assertEqual(copied["scene_code"], "")
        self.assertEqual(copied["created_by"], "bob")
        self.assertEqual(asyncio.run(self.version_repo.list_versions(new_code)), [])
        self.assertEqual(self.sdk.agents["tpl_agent"]["name"], "模板助手")

        second = self._use_template(created["id"], user="bob")
        self.assertEqual(second.status_code, 200)
        self.assertNotEqual(second.json()["id"], new_code)

    def test_orchestration_template_collects_snapshot_and_copies_members(self) -> None:
        self.sdk.seed(
            "planner",
            name="规划者",
            agent_type="NORMAL",
            system_prompt="负责规划",
            scene_code="P_SRC_MAIN",
            skills=["skill_a"],
            tools=["tool_a"],
            credentials={"key": "secret"},
        )
        self.sdk.seed(
            "analyst",
            name="分析师",
            agent_type="NORMAL",
            system_prompt="负责分析",
            scene_code="P_SRC_MEMBER",
            local_tools=["web_search"],
        )
        self.sdk.seed(
            "writer",
            name="撰写者",
            agent_type="NORMAL",
            system_prompt="负责撰写",
            scene_code="P_SRC_WRITER",
        )
        self.orchestrations.seed(
            "ORCH.REPORT",
            name="研报协作",
            pattern_type="PIPELINE_SEQUENTIAL",
            sub_agent_names=["analyst", "writer"],
            agent="planner",
            category="协作",
            description="分析后成稿",
        )
        body = {
            "template_type": "orchestration",
            "intent_type": "ORCH.REPORT",
            "name": "研报模板",
            "category": "协作",
        }
        self.assertEqual(self._collect(body, user="alice").status_code, 403)
        created = self._collect(body)
        self.assertEqual(created.status_code, 201)
        data = created.json()
        self.assertEqual(data["template_type"], "orchestration")
        self.assertEqual(data["intent_type"], "ORCH.REPORT")
        self.assertEqual(data["mapping_agent"], "planner")
        self.assertEqual(
            data["members"],
            [
                {
                    "source_agent_code": "planner",
                    "profile": {
                        "name": "规划者",
                        "agent_type": "NORMAL",
                        "description": "助手描述",
                        "system_prompt": "负责规划",
                    },
                },
                {
                    "source_agent_code": "analyst",
                    "profile": {
                        "name": "分析师",
                        "agent_type": "NORMAL",
                        "description": "助手描述",
                        "system_prompt": "负责分析",
                        "local_tools": ["web_search"],
                    },
                },
                {
                    "source_agent_code": "writer",
                    "profile": {
                        "name": "撰写者",
                        "agent_type": "NORMAL",
                        "description": "助手描述",
                        "system_prompt": "负责撰写",
                    },
                },
            ],
        )
        self.assertNotIn("skills", str(data["members"]))
        self.assertNotIn("scene_code", str(data["members"]))
        self.assertEqual(self._collect(body).status_code, 409)

        cards = self._call("GET", "/api/agent/template/agents").json()
        self.assertEqual(cards["total"], 1)
        card = cards["agents"][0]
        self.assertEqual(card["template_type"], "orchestration")
        self.assertEqual(card["pattern_type"], "PIPELINE_SEQUENTIAL")
        self.assertEqual(card["member_count"], 3)
        self.assertEqual(card["name"], "研报模板")

        used = self._use_template(created.json()["id"], user="bob")
        self.assertEqual(used.status_code, 200)
        result = used.json()
        self.assertEqual(result["template_type"], "orchestration")
        self.assertEqual(len(result["agents"]), 3)
        new_codes = result["agent_codes"]
        self.assertTrue(all(code.startswith("unscoped_") for code in new_codes))
        self.assertTrue(all(self.sdk.agents[code]["created_by"] == "bob" for code in new_codes))
        self.assertTrue(all(self.sdk.agents[code]["scene_code"] == "" for code in new_codes))
        self.assertTrue(all(asyncio.run(self.version_repo.list_versions(code)) == [] for code in new_codes))
        self.assertEqual(
            sorted(self.sdk.agents[code]["name"] for code in new_codes),
            sorted(["规划者-副本", "分析师-副本", "撰写者-副本"]),
        )
        self.assertNotIn("skills", self.sdk.agents[new_codes[0]])
        self.assertNotIn("tools", self.sdk.agents[new_codes[0]])
        self.assertNotIn("credentials", self.sdk.agents[new_codes[0]])
        new_intent = self.orchestrations.intents[result["intent_type"]]
        self.assertEqual(new_intent["name"], "研报协作-副本")
        self.assertEqual(new_intent["scene_code"], "")
        self.assertEqual(new_intent["pattern_type"], "PIPELINE_SEQUENTIAL")
        self.assertEqual(new_intent["sub_agent_names"], [new_codes[1], new_codes[2]])
        self.assertEqual(new_intent["agent"], new_codes[0])
        self.assertEqual(self.orchestrations.intents["ORCH.REPORT"]["agent"], "planner")
        self.assertEqual(
            self.orchestrations.intents["ORCH.REPORT"]["sub_agent_names"],
            ["analyst", "writer"],
        )

        again = self._use_template(created.json()["id"], user="bob")
        self.assertEqual(again.status_code, 200)
        self.assertTrue(set(again.json()["agent_codes"]).isdisjoint(new_codes))

    def test_template_validation_rejects_referenced_agent_and_invalid_orchestration(self) -> None:
        self.sdk.seed("analyst", name="分析师")
        self.sdk.seed("writer", name="撰写者")
        self.orchestrations.seed(
            "ORCH.ROUTE",
            pattern_type="ROUTING",
            sub_agent_names=["analyst", "writer"],
        )
        self.assertEqual(
            self._collect({
                "template_type": "agent",
                "source_agent_code": "analyst",
                "name": "单智能体模板",
            }).status_code,
            422,
        )
        self.assertEqual(
            self._collect({
                "template_type": "orchestration",
                "name": "缺编排",
            }).status_code,
            422,
        )
        self.assertEqual(
            self._collect({
                "template_type": "orchestration",
                "intent_type": "ORCH.MISSING",
                "name": "不存在",
            }).status_code,
            404,
        )
        self.orchestrations.seed(
            "ORCH.GRAPH",
            pattern_type="GRAPH",
            sub_agent_names=["analyst", "writer"],
        )
        self.assertEqual(
            self._collect({
                "template_type": "orchestration",
                "intent_type": "ORCH.GRAPH",
                "name": "预装配",
            }).status_code,
            422,
        )
        self.assertEqual(
            self._collect({
                "template_type": "expert_team",
                "source_agent_code": "analyst",
            }).status_code,
            422,
        )

    def test_delete_agent_referenced_by_orchestration_conflicts(self) -> None:
        self.sdk.seed("member_agent", owner="bob")
        self.sdk.seed("unused_agent", owner="bob")
        self.orchestrations.seed(
            "ORCH.REF",
            name="引用编排",
            pattern_type="ROUTING",
            sub_agent_names=["member_agent"],
        )
        blocked = self._call(
            "DELETE", "/platform/agents/member_agent", headers={"X-User-ID": "bob"}
        )
        self.assertEqual(blocked.status_code, 409)
        self.assertIn("引用编排", blocked.json()["detail"])
        self.assertIn("member_agent", self.sdk.agents)
        self.assertEqual(self.sdk.deleted, [])

        ok = self._call(
            "DELETE", "/platform/agents/unused_agent", headers={"X-User-ID": "bob"}
        )
        self.assertEqual(ok.status_code, 204)
        self.assertEqual(self.sdk.deleted, ["unused_agent"])

    def test_agent_list_marks_orchestration_members(self) -> None:
        self.sdk.seed("member_agent")
        self.sdk.seed("unused_agent")
        self.orchestrations.seed(
            "ORCH.MARK",
            pattern_type="ROUTING",
            sub_agent_names=["member_agent"],
            agent="member_agent",
        )
        listing = self._call("GET", "/platform/agents").json()
        by_code = {item["agent_code"]: item for item in listing["items"]}
        self.assertTrue(by_code["member_agent"]["is_orchestration_member"])
        self.assertEqual(
            by_code["member_agent"]["orchestration_intents"], ["ORCH.MARK"]
        )
        self.assertFalse(by_code["unused_agent"]["is_orchestration_member"])
        self.assertEqual(by_code["unused_agent"]["orchestration_intents"], [])

    def test_template_metadata_update_disable_and_delete(self) -> None:
        self.sdk.seed("tpl_agent", name="模板助手", agent_type="NORMAL")
        created = self._collect({
            "template_type": "agent",
            "source_agent_code": "tpl_agent",
            "agent_codes": ["tpl_agent"],
            "name": "旧名",
            "category": "原分类",
        })
        self.assertEqual(created.status_code, 201)
        template_id = created.json()["id"]
        self.assertEqual(
            self._call(
                "PUT",
                f"/api/agent/template/{template_id}",
                headers={"X-User-ID": "alice"},
                json={"name": "新名"},
            ).status_code,
            403,
        )
        updated = self._call(
            "PUT",
            f"/api/agent/template/{template_id}",
            headers={"X-User-ID": "admin"},
            json={"name": "新名", "category": "新分类"},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["name"], "新名")
        disabled = self._call(
            "PUT",
            f"/api/agent/template/{template_id}",
            headers={"X-User-ID": "admin"},
            json={"enabled": False},
        )
        self.assertEqual(disabled.status_code, 200)
        self.assertEqual(
            self._call("GET", "/api/agent/template/agents").json()["total"], 0
        )
        self.assertEqual(
            self._use_template(template_id, user="alice").status_code, 404
        )
        self.assertEqual(
            self._call(
                "DELETE",
                f"/api/agent/template/{template_id}",
                headers={"X-User-ID": "admin"},
            ).status_code,
            204,
        )
        self.assertEqual(
            self._call("GET", f"/api/agent/template/{template_id}").status_code,
            404,
        )

    def test_invalid_review_type_is_rejected(self) -> None:
        response = self._call(
            "POST",
            "/api/agent/market/reviews/any/approve",
            headers={"X-User-ID": "admin"},
            params={"review_type": "other"},
        )
        self.assertEqual(response.status_code, 422)


class TestOrchestrationPublishGate(unittest.TestCase):
    """编排审核通过即进入市场并占业务池，无需额外版本模型。"""

    def setUp(self) -> None:
        self.repo = InMemoryProductRepository()
        self.sdk = _FakeAgentService()
        self.orchestrations = _FakeOrchestrationService(self.sdk)
        self.orchestrations.seed("TASK.DECOMPOSE")
        self.orchestrations.intents["TASK.DECOMPOSE"]["created_by"] = "alice"
        self._patches = [
            patch.object(product_market, "get_product_repository", return_value=self.repo),
            patch.object(product_identity, "get_product_repository", return_value=self.repo),
            patch(
                "bocomadp.products.store.get_product_repository",
                return_value=self.repo,
            ),
            patch(
                "bocomadp.adapters.bocomagent.concurrency.concurrency_config._redis",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch.object(product_market, "_service", return_value=self.sdk),
            patch.object(
                product_market,
                "_orchestration_service",
                return_value=self.orchestrations,
            ),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()

    def _call(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = {"X-User-ID": "alice", **(kwargs.pop("headers", {}) or {})}
        kwargs["headers"] = headers

        async def run() -> httpx.Response:
            app = FastAPI()
            install_test_identity(app)
            app.include_router(product_identity.router)
            app.include_router(product_market.router)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                return await client.request(method, path, **kwargs)

        return asyncio.run(run())

    def test_approve_puts_orchestration_into_market(self) -> None:
        code = "TASK.DECOMPOSE"
        self.assertFalse(
            asyncio.run(product_market.is_target_published("orchestration", code))
        )
        resp = self._call(
            "POST",
            f"/api/agent/market/{code}/publish",
            json={**PUBLISH_BODY, "target_type": "orchestration"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], "reviewing")
        approve = self._call(
            "POST",
            f"/api/agent/market/reviews/{code}/approve",
            headers={"X-User-ID": "admin"},
            json={},
        )
        self.assertEqual(approve.status_code, 200)
        self.assertTrue(asyncio.run(product_market.is_orchestration_published(code)))
        self.assertTrue(
            asyncio.run(product_market.is_target_published("orchestration", code))
        )


if __name__ == "__main__":
    unittest.main()
