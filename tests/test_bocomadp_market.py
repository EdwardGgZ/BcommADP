"""平台发布审核、审批人与可见性契约测试。"""

from __future__ import annotations

import asyncio
import unittest
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from bocomadp.products import identity as product_identity
from bocomadp.products import market as product_market
from bocomadp.products.store import InMemoryProductRepository
from bocomadp.routers import agent as agent_routes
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
            "createdBy": owner,
            **extra,
        }

    async def list_agents(
        self, *, limit: int = 100, offset: int = 0, keyword: str | None = None
    ) -> dict[str, Any]:
        items = list(self.agents.values())
        if keyword:
            items = [i for i in items if keyword in str(i.get("name", ""))]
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
        payload["createdBy"] = operator or ""
        self.agents[new_agent_code] = payload
        self.copied.append((source_agent_code, new_agent_code, operator))
        return dict(payload)

    async def delete_agent(self, agent_code: str) -> None:
        self.deleted.append(agent_code)
        self.agents.pop(agent_code, None)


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
        self.version_codes: list[str] = []

        async def record_version(agent_code: str) -> None:
            self.version_codes.append(agent_code)

        self._patches = [
            patch.object(product_market, "get_product_repository", return_value=self.repo),
            patch.object(product_identity, "get_product_repository", return_value=self.repo),
            patch.object(product_market, "_service", return_value=self.sdk),
            patch.object(agent_routes, "_service", return_value=self.sdk),
            patch.object(
                product_market,
                "record_first_version",
                new=AsyncMock(side_effect=record_version),
            ),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()

    def _app(self) -> FastAPI:
        app = FastAPI()
        app.include_router(product_identity.router)
        app.include_router(product_market.router)
        app.include_router(agent_routes.router)
        return app

    def _call(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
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

    def test_my_role_and_reviewer_management(self) -> None:
        admin = {"X-User-ID": "admin"}
        alice = {"X-User-ID": "alice"}

        role = self._call("GET", "/api/agent/market/my-role", headers=admin).json()
        self.assertEqual(role, {"role": "reviewer", "roles": ["reviewer"]})
        role = self._call("GET", "/api/agent/market/my-role", headers=alice).json()
        self.assertEqual(role, {"role": "user", "roles": ["user"]})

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
        config = {
            "id": "cfg-1",
            "user_id": "alice",
            "agent_code": "purge_agent",
            "config_type": "ellm",
            "payload": {},
        }
        asyncio.run(self.repo.insert("agent_configs", config))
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
        self.assertEqual(asyncio.run(self.repo.list("agent_configs")), [])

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
        self.assertFalse(card["is_team"])
        self.assertEqual(card["data"]["name"], "办公模板")
        categories = self._call("GET", "/api/agent/template/categories").json()
        self.assertEqual(categories["categories"], ["办公"])

    def test_template_use_copies_single_agent_into_developer_space(self) -> None:
        self.sdk.seed(
            "tpl_agent", name="模板助手", description="说明", agent_type="NORMAL"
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
        self.assertFalse(data["is_team"])
        self.assertEqual(len(data["agents"]), 1)
        new_code = data["id"]
        self.assertTrue(new_code.startswith("unscoped_"))
        self.assertEqual(data["agent_code"], new_code)
        copied = self.sdk.agents[new_code]
        self.assertEqual(copied["name"], "模板助手-副本")
        self.assertEqual(copied["scene_code"], "")
        self.assertEqual(copied["createdBy"], "bob")
        self.assertIn(new_code, self.version_codes)
        self.assertEqual(self.sdk.agents["tpl_agent"]["name"], "模板助手")

        second = self._use_template(created["id"], user="bob")
        self.assertEqual(second.status_code, 200)
        self.assertNotEqual(second.json()["id"], new_code)

    def test_expert_team_template_copies_whole_group(self) -> None:
        self.sdk.seed("team_lead", name="团长", agent_type="专家团")
        self.sdk.seed("team_member_1", name="成员一", agent_type="NORMAL")
        self.sdk.seed("team_member_2", name="成员二", agent_type="NORMAL")
        stamp = "2026-01-01T00:00:00"
        for index, member in enumerate(("team_member_1", "team_member_2"), start=1):
            asyncio.run(self.repo.insert("team_members", {
                "id": f"tm{index}",
                "user_id": "alice",
                "agent_code": "team_lead",
                "payload": {"member_agent_code": member, "origin": "self_built"},
                "created_at": stamp,
                "updated_at": stamp,
            }))
        asyncio.run(self.repo.insert("teams", {
            "id": "team1",
            "user_id": "alice",
            "agent_code": "team_lead",
            "payload": {
                "mode": "workflow",
                "handoff": {"enabled": True, "steps": ["team_member_1", "team_member_2"]},
            },
            "created_at": stamp,
            "updated_at": stamp,
        }))
        created = self._collect({
            "template_type": "expert_team",
            "source_agent_code": "team_lead",
            "agent_codes": ["team_lead"],
            "name": "专家团模板",
            "category": "协作",
        })
        self.assertEqual(created.status_code, 201)
        template_id = created.json()["id"]
        used = self._use_template(template_id, user="alice")
        self.assertEqual(used.status_code, 200)
        data = used.json()
        self.assertEqual(data["template_type"], "expert_team")
        self.assertTrue(data["is_team"])
        self.assertEqual(len(data["agents"]), 3)
        new_leader = data["id"]
        self.assertEqual(self.sdk.agents[new_leader]["agent_type"], "专家团")
        self.assertEqual(self.sdk.agents[new_leader]["createdBy"], "alice")
        member_codes = {
            item["agent_code"] for item in data["agents"]
            if not item["is_team"]
        }
        self.assertEqual(len(member_codes), 2)
        new_rows = asyncio.run(
            self.repo.list("team_members", filters={"agent_code": new_leader})
        )
        self.assertEqual(len(new_rows), 2)
        self.assertEqual(
            {row["payload"]["member_agent_code"] for row in new_rows},
            member_codes,
        )
        new_team = asyncio.run(
            self.repo.list("teams", filters={"agent_code": new_leader})
        )[0]
        steps = set(new_team["payload"]["handoff"]["steps"])
        self.assertEqual(steps, member_codes)
        old_rows = asyncio.run(
            self.repo.list("team_members", filters={"agent_code": "team_lead"})
        )
        self.assertEqual(len(old_rows), 2)

        bad = self._collect({
            "template_type": "expert_team",
            "source_agent_code": "team_member_1",
            "agent_codes": ["team_member_1"],
        })
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(
            self._collect({
                "template_type": "agent",
                "source_agent_code": "team_lead",
                "agent_codes": ["team_lead"],
            }).status_code,
            422,
        )

    def test_multi_agent_template_copies_bundle_and_validates(self) -> None:
        self.sdk.seed("alpha_agent", name="Alpha Agent", agent_type="NORMAL")
        self.sdk.seed("beta_agent", name="Beta Agent", agent_type="NORMAL")
        too_few = self._collect({
            "template_type": "multi_agent",
            "agent_codes": ["alpha_agent"],
            "name": "组合",
        })
        self.assertEqual(too_few.status_code, 422)
        body = {
            "template_type": "multi_agent",
            "source_agent_code": "alpha_agent",
            "agent_codes": ["alpha_agent", "beta_agent"],
            "name": "双子组合",
            "category": "组合",
        }
        created = self._collect(body)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["agent_codes"], ["alpha_agent", "beta_agent"])
        self.assertEqual(
            self._collect({**body, "agent_codes": ["beta_agent", "alpha_agent"]}).status_code,
            409,
        )
        used = self._use_template(created.json()["id"], user="bob")
        self.assertEqual(used.status_code, 200)
        data = used.json()
        self.assertEqual(data["template_type"], "multi_agent")
        self.assertEqual(len(data["agents"]), 2)
        new_codes = data["agent_codes"]
        self.assertEqual(len(set(new_codes)), 2)
        self.assertTrue(all(code.startswith("unscoped_") for code in new_codes))
        self.assertTrue(all(self.sdk.agents[code]["createdBy"] == "bob" for code in new_codes))
        self.assertTrue(all(code in self.version_codes for code in new_codes))
        self.assertEqual(
            sorted(self.sdk.agents[code]["name"] for code in new_codes),
            ["Alpha Agent-副本", "Beta Agent-副本"],
        )
        again = self._use_template(created.json()["id"], user="bob")
        self.assertEqual(again.status_code, 200)
        self.assertTrue(set(again.json()["agent_codes"]).isdisjoint(new_codes))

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


if __name__ == "__main__":
    unittest.main()
