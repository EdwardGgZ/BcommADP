"""平台报表、编排与各产品资源的 owner 隔离测试。"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from identity_support import install_test_identity

from bocomadp.products import (
    credentials as product_credentials,
    identity as product_identity,
    knowledge as product_knowledge,
    market as product_market,
    operations as product_operations,
    orchestration as product_orchestration,
    schedules as product_schedules,
    tools as product_tools,
    usage as product_usage,
)
from bocomadp.products.store import InMemoryProductRepository
from bocomadp.routers import monitor as monitor_routes
from bocomadp.services.monitor_service import MonitorService


class _BaseCase(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = InMemoryProductRepository()

    def _client(self, app: FastAPI) -> Any:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

    def _call(
        self,
        app: FastAPI,
        method: str,
        path: str,
        *,
        user: str,
        json: dict[str, Any] | None = None,
    ) -> httpx.Response:
        async def run() -> httpx.Response:
            async with self._client(app) as client:
                return await client.request(
                    method, path, headers={"X-User-ID": user}, json=json
                )

        return asyncio.run(run())


class IdentityHeaderTests(unittest.TestCase):
    def test_current_user_reads_trusted_guwp_principal(self) -> None:
        request = SimpleNamespace(
            state=SimpleNamespace(user=SimpleNamespace(user_id="张三"))
        )
        self.assertEqual(product_identity.current_user(request), "张三")
        request_without_user = SimpleNamespace(
            state=SimpleNamespace(), query_params={}
        )
        with self.assertRaises(Exception) as ctx:
            product_identity.current_user(request_without_user)
        self.assertEqual(ctx.exception.status_code, 401)
        spoofed = SimpleNamespace(
            headers={"X-User-ID": "admin"},
            state=SimpleNamespace(),
            query_params={},
        )
        with self.assertRaises(Exception):
            product_identity.current_user(spoofed)


class MonitorOwnershipTests(_BaseCase):
    class _FakeSdk:
        def __init__(self) -> None:
            self.agents = [
                {"agentCode": "a1", "createdBy": "alice", "status": 1},
                {"agentCode": "b1", "createdBy": "bob", "status": 1},
            ]
            self.sessions = [
                {
                    "id": "s1",
                    "userId": "alice",
                    "agentCode": "a1",
                    "createdAt": "2026-12-02T10:00:00",
                },
                {
                    "id": "s2",
                    "userId": "bob",
                    "agentCode": "b1",
                    "createdAt": "2026-12-02T10:00:00",
                },
            ]

        async def list_agents(self, **kwargs: Any) -> dict[str, Any]:
            owner = kwargs.get("owner")
            items = [
                item
                for item in self.agents
                if owner is None or item.get("createdBy") == owner
            ]
            return {"items": items, "total": len(items)}

        async def list_sdk_sessions(self, **_: Any) -> list[dict[str, Any]]:
            return self.sessions

        async def list_session_messages(
            self, session_id: str, **_: Any
        ) -> list[dict[str, Any]]:
            return [{"role": "user", "content": "hi"}]

    def test_monitor_service_scopes_agents_and_sessions_by_owner(self) -> None:
        service = MonitorService(self._FakeSdk())
        own = asyncio.run(
            service.overview(
                start=date(2026, 12, 1),
                end=date(2026, 12, 3),
                owner="alice",
            )
        )
        self.assertEqual(own["total_agents"], 1)
        self.assertEqual(own["active_agents"], 1)
        self.assertEqual(own["call_count"], 1)
        all_data = asyncio.run(
            service.overview(
                start=date(2026, 12, 1),
                end=date(2026, 12, 3),
                owner=None,
            )
        )
        self.assertEqual(all_data["total_agents"], 2)
        self.assertEqual(all_data["call_count"], 2)
        trend = asyncio.run(
            service.trend(
                start=date(2026, 12, 1),
                end=date(2026, 12, 3),
                owner="bob",
            )
        )
        self.assertEqual(trend["days"][1]["session_count"], 1)
        self.assertEqual(trend["days"][1]["user_turns"], 1)

    def test_monitor_route_uses_request_owner(self) -> None:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(monitor_routes.router)
        fake = MonitorService(self._FakeSdk())
        with (
            patch.object(
                product_identity,
                "get_product_repository",
                return_value=self.repo,
            ),
            patch.object(monitor_routes, "_service", return_value=fake),
        ):
            alice = self._call(
                app,
                "GET",
                "/platform/monitor/overview",
                user="alice",
            )
            admin = self._call(
                app,
                "GET",
                "/platform/monitor/overview",
                user="admin",
            )
        self.assertEqual(alice.json()["data"]["total_agents"], 1)
        self.assertEqual(admin.json()["data"]["total_agents"], 2)


class UsageOwnershipTests(_BaseCase):
    def _app(self) -> FastAPI:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(product_usage.router)
        return app

    def test_usage_reads_are_owner_scoped_and_writes_checked(self) -> None:
        for user, agent, tokens in (
            ("alice", "a1", 10),
            ("bob", "b1", 90),
        ):
            asyncio.run(
                self.repo.insert(
                    "usage_records",
                    {
                        "id": f"u-{user}",
                        "user_id": user,
                        "agent_code": agent,
                        "payload": {
                            "session_id": f"s-{user}",
                            "tokens": tokens,
                        },
                        "created_at": "2026-12-02T00:00:00",
                        "updated_at": "2026-12-02T00:00:00",
                    },
                )
            )
        with (
            patch.object(
                product_usage, "get_product_repository", return_value=self.repo
            ),
            patch.object(
                product_identity,
                "get_product_repository",
                return_value=self.repo,
            ),
        ):
            agents = self._call(
                self._app(), "GET", "/api/sessions/usage/agents", user="alice"
            )
            history = self._call(
                self._app(), "GET", "/api/sessions/usage/history", user="alice"
            )
            session = self._call(
                self._app(),
                "GET",
                "/api/sessions/s-bob/usage",
                user="alice",
            )
            admin_agents = self._call(
                self._app(), "GET", "/api/sessions/usage/agents", user="admin"
            )
            forbidden = self._call(
                self._app(),
                "PUT",
                "/api/sessions/usage",
                user="alice",
                json={"id": "u-bob", "tokens": 1},
            )
        self.assertEqual(
            [item["agent_code"] for item in agents.json()["items"]], ["a1"]
        )
        self.assertEqual(
            [item["agent_code"] for item in history.json()["items"]], ["a1"]
        )
        self.assertEqual(session.json()["total_tokens"], 0)
        self.assertEqual(admin_agents.json()["total"], 2)
        self.assertEqual(forbidden.status_code, 403)


class OrchestrationOwnershipTests(_BaseCase):
    class _FakeClient:
        def __init__(self) -> None:
            self.intents: dict[str, dict[str, Any]] = {}
            self.mappings: dict[str, dict[str, Any]] = {}

        async def list_resources(
            self, resource: str, *, limit: int = 200, offset: int = 0
        ) -> dict[str, Any]:
            if resource == "intents":
                items = list(self.intents.values())
            else:
                items = list(self.mappings.values())
            return {"items": items, "total": len(items)}

        async def create_resource(
            self, resource: str, payload: dict[str, Any]
        ) -> dict[str, Any]:
            key = payload["intent_type"]
            if resource == "intents":
                self.intents[key] = {
                    "intentType": key,
                    "intentName": payload.get("intent_name", ""),
                    "patternType": payload.get("pattern_type"),
                    "subAgentNames": payload.get("sub_agent_names", []),
                }
            else:
                self.mappings[key] = {
                    "intentType": key,
                    "agent": payload.get("agent"),
                }
            return {"item": self.intents.get(key) or self.mappings[key]}

        async def update_resource(
            self, resource: str, code: str, *, payload: dict[str, Any]
        ) -> dict[str, Any]:
            self.intents[code].update({
                "intentName": payload.get("intent_name"),
                "subAgentNames": payload.get("sub_agent_names"),
            })
            if "agent" in payload:
                self.mappings.setdefault(code, {})["agent"] = payload["agent"]
            return {"item": self.intents[code]}

        async def delete_resource(self, resource: str, code: str) -> None:
            self.intents.pop(code, None)
            self.mappings.pop(code, None)

    class _FakeAgents:
        def __init__(self) -> None:
            self.agents = {
                "a1": {"agent_code": "a1", "name": "A1", "created_by": "alice"},
                "b1": {"agent_code": "b1", "name": "B1", "created_by": "bob"},
            }

        async def list_agents(
            self,
            *,
            limit: int = 100,
            offset: int = 0,
            keyword: str | None = None,
            owner: str | None = None,
        ) -> dict[str, Any]:
            items = [
                item
                for item in self.agents.values()
                if owner is None or item.get("created_by") == owner
            ]
            return {"items": items, "total": len(items)}

        async def get_agent(self, agent_code: str) -> dict[str, Any]:
            return dict(self.agents[agent_code])

    def test_orchestration_create_list_and_access_are_owner_scoped(self) -> None:
        service = product_orchestration.OrchestrationService(
            self._FakeClient(), self._FakeAgents(), repository=self.repo
        )
        alice = asyncio.run(
            service.create_orchestration(
                {
                    "name": "A 编排",
                    "pattern_type": "ROUTING",
                    "sub_agent_names": ["a1"],
                },
                operator="alice",
            )
        )
        bob = asyncio.run(
            service.create_orchestration(
                {
                    "name": "B 编排",
                    "pattern_type": "ROUTING",
                    "sub_agent_names": ["b1"],
                },
                operator="bob",
            )
        )
        alice_list = asyncio.run(
            service.list_orchestrations(owner="alice")
        )
        self.assertEqual(
            [item["intent_type"] for item in alice_list["items"]],
            [alice["intent_type"]],
        )
        with self.assertRaises(product_orchestration.OrchestrationError) as ctx:
            asyncio.run(
                service.get_orchestration(
                    bob["intent_type"], operator="alice"
                )
            )
        self.assertEqual(ctx.exception.status_code, 403)
        with self.assertRaises(product_orchestration.OrchestrationError) as ctx2:
            asyncio.run(
                service.delete_orchestration(
                    bob["intent_type"], operator="alice"
                )
            )
        self.assertEqual(ctx2.exception.status_code, 403)
        all_view = asyncio.run(
            service.get_orchestration(
                bob["intent_type"], operator="admin", include_all=True
            )
        )
        self.assertEqual(all_view["intent_type"], bob["intent_type"])

    def test_orchestration_route_scopes_list_by_header(self) -> None:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(product_orchestration.router)
        service = product_orchestration.OrchestrationService(
            self._FakeClient(), self._FakeAgents(), repository=self.repo
        )
        asyncio.run(
            service.create_orchestration(
                {
                    "name": "A 编排",
                    "pattern_type": "ROUTING",
                    "sub_agent_names": ["a1"],
                },
                operator="alice",
            )
        )
        asyncio.run(
            service.create_orchestration(
                {
                    "name": "B 编排",
                    "pattern_type": "ROUTING",
                    "sub_agent_names": ["b1"],
                },
                operator="bob",
            )
        )
        with (
            patch.object(
                product_orchestration, "_service", return_value=service
            ),
            patch.object(
                product_identity,
                "get_product_repository",
                return_value=self.repo,
            ),
            patch.object(
                product_market,
                "get_product_repository",
                return_value=self.repo,
            ),
        ):
            alice = self._call(
                app, "GET", "/platform/orchestrations", user="alice"
            )
            admin = self._call(
                app, "GET", "/platform/orchestrations", user="admin"
            )
        self.assertEqual(alice.json()["total"], 1)
        self.assertEqual(alice.json()["items"][0]["name"], "A 编排")
        self.assertEqual(admin.json()["total"], 2)


class KnowledgeOwnershipTests(_BaseCase):
    def _app(self) -> FastAPI:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(product_knowledge.router)
        return app

    def test_knowledge_base_crud_and_search_are_owner_scoped(self) -> None:
        class _Search:
            async def search_knowledge(self, query, *, user_code=""):
                return {"available": True, "results": [], "total": 0}

        with (
            patch.object(
                product_knowledge,
                "get_product_repository",
                return_value=self.repo,
            ),
            patch.object(
                product_identity,
                "get_product_repository",
                return_value=self.repo,
            ),
            patch.object(
                product_knowledge, "get_knowledge_port", return_value=_Search()
            ),
        ):
            created = self._call(
                self._app(),
                "POST",
                "/api/knowledge_bases/",
                user="alice",
                json={"name": "A 知识库"},
            )
            kb_id = created.json()["knowledge_base_id"]
            bob_list = self._call(
                self._app(), "GET", "/api/knowledge_bases/", user="bob"
            )
            bob_get = self._call(
                self._app(),
                "GET",
                f"/api/knowledge_bases/{kb_id}",
                user="bob",
            )
            bob_patch = self._call(
                self._app(),
                "PATCH",
                f"/api/knowledge_bases/{kb_id}",
                user="bob",
                json={"name": "改坏"},
            )
            bob_docs = self._call(
                self._app(),
                "GET",
                f"/api/knowledge_bases/{kb_id}/documents",
                user="bob",
            )
            bob_search = self._call(
                self._app(),
                "POST",
                f"/api/knowledge_bases/{kb_id}/search",
                user="bob",
                json={"query": "测试"},
            )
            bob_delete = self._call(
                self._app(),
                "DELETE",
                f"/api/knowledge_bases/{kb_id}",
                user="bob",
            )
            alice_search = self._call(
                self._app(),
                "POST",
                f"/api/knowledge_bases/{kb_id}/search",
                user="alice",
                json={"query": "测试"},
            )
            admin_get = self._call(
                self._app(),
                "GET",
                f"/api/knowledge_bases/{kb_id}",
                user="admin",
            )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(bob_list.json()["total"], 0)
        self.assertEqual(bob_get.status_code, 403)
        self.assertEqual(bob_patch.status_code, 403)
        self.assertEqual(bob_docs.status_code, 403)
        self.assertEqual(bob_search.status_code, 403)
        self.assertEqual(bob_delete.status_code, 403)
        self.assertEqual(alice_search.status_code, 200)
        self.assertEqual(admin_get.status_code, 200)


class KnowledgeSpaceGatewayTests(_BaseCase):
    def _app(self) -> FastAPI:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(product_knowledge.router)
        return app

    def test_space_catalog_and_personal_categories_proxy(self) -> None:
        config = SimpleNamespace(
            api_url="http://gw/queryPageKnSpace.do",
            personal_category_api_url="http://gw/queryCategorysByPage.do",
            timeout=20.0,
        )
        calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []

        async def fake_gateway_post(
            url, message, *, timeout, headers, service_name
        ):
            calls.append((url, message, headers))
            if url.endswith("queryPageKnSpace.do"):
                return {
                    "total": 1,
                    "data": [
                        {
                            "spaceInfo": {
                                "spaceId": "SP00000011",
                                "spaceName": "制度知识库",
                                "spaceDes": "行内制度",
                                "spaceCategory": 2,
                                "belongOrgName": "总行",
                            }
                        }
                    ],
                }
            return {
                "total": 1,
                "infos": [
                    {
                        "id": "CAT-1",
                        "name": "我的个人分类",
                        "createTime": "2026-01-01",
                    }
                ],
            }

        with (
            patch.object(
                product_knowledge,
                "get_knowledge_space_config",
                return_value=config,
            ),
            patch.object(
                product_knowledge, "_gateway_post", new=fake_gateway_post
            ),
        ):
            spaces = self._call(
                self._app(),
                "GET",
                "/api/knowledge_bases/spaces?category=2&page=1&size=20",
                user="alice",
            )
            all_spaces = self._call(
                self._app(),
                "GET",
                "/api/knowledge_bases/spaces",
                user="alice",
            )
            personal = self._call(
                self._app(),
                "GET",
                "/api/knowledge_bases/personal-categories?page=1&size=20",
                user="alice",
            )
        self.assertEqual(spaces.status_code, 200)
        self.assertEqual(spaces.json()["total"], 1)
        self.assertEqual(
            spaces.json()["items"],
            [
                {
                    "spaceId": "SP00000011",
                    "spaceName": "制度知识库",
                    "spaceDes": "行内制度",
                    "spaceCategory": 2,
                    "belongOrgName": "总行",
                    "createTime": None,
                    "updateTime": None,
                }
            ],
        )
        self.assertEqual(all_spaces.status_code, 200)
        self.assertEqual(personal.status_code, 200)
        self.assertEqual(
            personal.json()["items"][0]["spaceId"], "CAT-1"
        )
        self.assertEqual(
            personal.json()["items"][0]["spaceName"], "我的个人分类"
        )
        first_param = calls[0][1]["REQ_BODY"]["param"]
        self.assertEqual(first_param["userCode"], "alice")
        self.assertEqual(first_param["spaceCategory"], 2)
        self.assertEqual(calls[0][2]["userCode"], "alice")
        self.assertNotIn("spaceCategory", calls[1][1]["REQ_BODY"]["param"])
        personal_param = calls[2][1]["REQ_BODY"]["param"]
        self.assertEqual(personal_param["sourceSystem"], "1010")
        self.assertEqual(personal_param["categoryType"], 1)


class ScheduleOwnershipTests(_BaseCase):
    def _app(self) -> FastAPI:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(product_schedules.router)
        return app

    def test_schedule_crud_isolated_and_agent_owner_checked(self) -> None:
        class _Agents:
            async def get_agent(self, agent_code: str) -> dict[str, Any]:
                owners = {"a-agent": "alice", "b-agent": "bob"}
                return {
                    "agent_code": agent_code,
                    "created_by": owners[agent_code],
                }

        with (
            patch.object(
                product_schedules,
                "get_product_repository",
                return_value=self.repo,
            ),
            patch.object(
                product_identity,
                "get_product_repository",
                return_value=self.repo,
            ),
            patch.object(
                product_schedules, "AgentService", return_value=_Agents()
            ),
        ):
            created = self._call(
                self._app(),
                "POST",
                "/api/schedule/",
                user="alice",
                json={
                    "name": "日报",
                    "cron_expression": "0 9 * * *",
                    "agent_code": "a-agent",
                },
            )
            schedule_id = created.json()["schedule_id"]
            cross_agent = self._call(
                self._app(),
                "POST",
                "/api/schedule/",
                user="alice",
                json={
                    "name": "越权任务",
                    "cron_expression": "0 9 * * *",
                    "agent_code": "b-agent",
                },
            )
            bob_list = self._call(
                self._app(), "GET", "/api/schedule/", user="bob"
            )
            bob_get = self._call(
                self._app(),
                "GET",
                f"/api/schedule/{schedule_id}",
                user="bob",
            )
            bob_patch = self._call(
                self._app(),
                "PATCH",
                f"/api/schedule/{schedule_id}",
                user="bob",
                json={"enabled": False},
            )
            bob_sessions = self._call(
                self._app(),
                "GET",
                f"/api/schedule/{schedule_id}/sessions",
                user="bob",
            )
            bob_delete = self._call(
                self._app(),
                "DELETE",
                f"/api/schedule/{schedule_id}",
                user="bob",
            )
            admin_list = self._call(
                self._app(), "GET", "/api/schedule/", user="admin"
            )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(cross_agent.status_code, 403)
        self.assertEqual(bob_list.json()["total"], 0)
        self.assertEqual(bob_get.status_code, 403)
        self.assertEqual(bob_patch.status_code, 403)
        self.assertEqual(bob_sessions.status_code, 403)
        self.assertEqual(bob_delete.status_code, 403)
        self.assertEqual(admin_list.json()["total"], 1)


class CredentialOwnershipTests(_BaseCase):
    def _app(self) -> FastAPI:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(product_credentials.router)
        return app

    def test_credential_crud_and_model_payload_owner_scoped(self) -> None:
        with (
            patch.object(
                product_credentials,
                "get_product_repository",
                return_value=self.repo,
            ),
            patch.object(
                product_identity,
                "get_product_repository",
                return_value=self.repo,
            ),
        ):
            created = self._call(
                self._app(),
                "POST",
                "/api/credential/",
                user="alice",
                json={"data": {"type": "deepseek", "name": "A 凭证"}},
            )
            credential_id = created.json()["credential_id"]
            bob_list = self._call(
                self._app(), "GET", "/api/credential/", user="bob"
            )
            bob_get = self._call(
                self._app(),
                "GET",
                f"/api/model/credential?credential_id={credential_id}",
                user="bob",
            )
            bob_patch = self._call(
                self._app(),
                "PATCH",
                f"/api/model/credential/{credential_id}",
                user="bob",
                json={"data": {"type": "deepseek", "api_key": "bad"}},
            )
            bob_delete = self._call(
                self._app(),
                "DELETE",
                f"/api/credential/{credential_id}",
                user="bob",
            )
            admin_list = self._call(
                self._app(), "GET", "/api/credential/", user="admin"
            )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(bob_list.json()["total"], 0)
        self.assertEqual(bob_get.status_code, 403)
        self.assertEqual(bob_patch.status_code, 403)
        self.assertEqual(bob_delete.status_code, 403)
        self.assertEqual(admin_list.json()["total"], 1)

    def test_scene_credential_reuse_is_per_user(self) -> None:
        with patch.object(
            product_credentials,
            "get_product_repository",
            return_value=self.repo,
        ):
            alice_id = asyncio.run(
                product_credentials.ensure_scene_credential(
                    "SCENE-1", user_id="alice"
                )
            )
            bob_id = asyncio.run(
                product_credentials.ensure_scene_credential(
                    "SCENE-1", user_id="bob"
                )
            )
            again = asyncio.run(
                product_credentials.ensure_scene_credential(
                    "SCENE-1", user_id="alice"
                )
            )
        self.assertEqual(alice_id, again)
        self.assertNotEqual(alice_id, bob_id)
        alice_rows = asyncio.run(
            self.repo.list("credentials", filters={"user_id": "alice"})
        )
        self.assertEqual([row["id"] for row in alice_rows], [alice_id])

    def test_agent_credential_binding_requires_agent_and_credential_owner(self) -> None:
        class _Agents:
            async def get_agent(self, agent_code: str) -> dict[str, Any]:
                return {
                    "agent_code": agent_code,
                    "created_by": "alice" if agent_code == "a-agent" else "bob",
                }

        with (
            patch.object(
                product_credentials,
                "get_product_repository",
                return_value=self.repo,
            ),
            patch.object(
                product_identity,
                "get_product_repository",
                return_value=self.repo,
            ),
            patch.object(
                product_credentials, "AgentService", return_value=_Agents()
            ),
        ):
            credential_id = self._call(
                self._app(),
                "POST",
                "/api/credential/",
                user="alice",
                json={"data": {"type": "bocom_ellm_credential"}},
            ).json()["credential_id"]
            bob_credential = self._call(
                self._app(),
                "POST",
                "/api/credential/",
                user="bob",
                json={"data": {"type": "bocom_ellm_credential"}},
            ).json()["credential_id"]
            bound = self._call(
                self._app(),
                "POST",
                "/api/agent-credential",
                user="alice",
                json={
                    "agent_code": "a-agent",
                    "credential_id": credential_id,
                },
            )
            cross_agent = self._call(
                self._app(),
                "POST",
                "/api/agent-credential",
                user="alice",
                json={
                    "agent_code": "b-agent",
                    "credential_id": credential_id,
                },
            )
            cross_credential = self._call(
                self._app(),
                "POST",
                "/api/agent-credential",
                user="alice",
                json={
                    "agent_code": "a-agent",
                    "credential_id": bob_credential,
                },
            )
            bob_get = self._call(
                self._app(),
                "GET",
                "/api/agent-credential/a-agent",
                user="bob",
            )
            alice_get = self._call(
                self._app(),
                "GET",
                "/api/agent-credential/a-agent",
                user="alice",
            )
        self.assertEqual(bound.status_code, 200)
        self.assertEqual(cross_agent.status_code, 403)
        self.assertEqual(cross_credential.status_code, 403)
        self.assertEqual(bob_get.status_code, 403)
        self.assertEqual(alice_get.status_code, 200)
        self.assertEqual(alice_get.json()["total"], 1)


class OperationAndUploadOwnershipTests(_BaseCase):
    def _app(self) -> FastAPI:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(product_operations.router)
        return app

    def test_operation_logs_and_uploads_owner_scoped(self) -> None:
        for user in ("alice", "bob"):
            asyncio.run(
                self.repo.insert(
                    "operation_logs",
                    {
                        "id": f"log-{user}",
                        "user_id": user,
                        "agent_code": f"{user}-agent",
                        "action": "create",
                        "created_at": "2026-12-02T00:00:00",
                        "updated_at": "2026-12-02T00:00:00",
                    },
                )
            )
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "s1").mkdir(parents=True, exist_ok=True)
        (root / "s1" / "a.txt").write_bytes(b"hello")
        asyncio.run(
            self.repo.insert(
                "uploads",
                {
                    "id": "up-a",
                    "user_id": "alice",
                    "payload": {
                        "session_id": "s1",
                        "filename": "a.txt",
                        "path": str(root / "s1" / "a.txt"),
                    },
                    "created_at": "2026-12-02T00:00:00",
                    "updated_at": "2026-12-02T00:00:00",
                },
            )
        )
        with (
            patch.object(
                product_operations,
                "get_product_repository",
                return_value=self.repo,
            ),
            patch.object(
                product_identity,
                "get_product_repository",
                return_value=self.repo,
            ),
            patch.object(product_knowledge, "BLOB_ROOT", root),
        ):
            logs_alice = self._call(
                self._app(), "GET", "/api/agent/operation-logs", user="alice"
            )
            logs_admin = self._call(
                self._app(), "GET", "/api/agent/operation-logs", user="admin"
            )
            uploads_alice = self._call(
                self._app(), "GET", "/api/files/uploads", user="alice"
            )
            uploads_bob = self._call(
                self._app(),
                "GET",
                "/api/files/uploads?user_id=alice",
                user="bob",
            )
            bob_download = self._call(
                self._app(),
                "GET",
                "/api/files/upload/download?session_id=s1&filename=a.txt",
                user="bob",
            )
            alice_download = self._call(
                self._app(),
                "GET",
                "/api/files/upload/download?session_id=s1&filename=a.txt",
                user="alice",
            )
            bob_delete = self._call(
                self._app(),
                "DELETE",
                "/api/files/upload/up-a",
                user="bob",
            )
            alice_delete = self._call(
                self._app(),
                "DELETE",
                "/api/files/upload/up-a",
                user="alice",
            )
        self.assertEqual(logs_alice.json()["total"], 1)
        self.assertEqual(logs_alice.json()["items"][0]["user_id"], "alice")
        self.assertEqual(logs_admin.json()["total"], 2)
        self.assertEqual(uploads_alice.json()["total"], 1)
        self.assertEqual(uploads_bob.json()["total"], 0)
        self.assertEqual(bob_download.status_code, 403)
        self.assertEqual(alice_download.status_code, 200)
        self.assertEqual(bob_delete.status_code, 403)
        self.assertEqual(alice_delete.status_code, 204)


class PlatformMcpOwnershipTests(_BaseCase):
    def _app(self) -> FastAPI:
        app = FastAPI()
        install_test_identity(app)
        app.include_router(product_tools.router)
        return app

    def test_platform_mcp_install_and_crud_are_owner_scoped(self) -> None:
        asyncio.run(
            self.repo.insert(
                "hub_cards",
                {
                    "id": "card-1",
                    "hub_id": "local",
                    "card_type": "mcp",
                    "name": "mcp-demo",
                    "display_name": "演示 MCP",
                    "description": "desc",
                    "payload": {"version": "1.0"},
                    "created_at": "2026-12-02T00:00:00",
                    "updated_at": "2026-12-02T00:00:00",
                },
            )
        )
        with (
            patch.object(
                product_tools, "get_backend", return_value="platform"
            ),
            patch.object(
                product_tools,
                "get_product_repository",
                return_value=self.repo,
            ),
            patch.object(
                product_identity,
                "get_product_repository",
                return_value=self.repo,
            ),
        ):
            installed = self._call(
                self._app(),
                "POST",
                "/api/hub/mcp/local/cards/card-1/install",
                user="alice",
                json={"name": "m1"},
            )
            mcp_id = installed.json()["id"]
            bob_list = self._call(
                self._app(), "GET", "/api/mcps", user="bob"
            )
            bob_get = self._call(
                self._app(), "GET", f"/api/mcp/{mcp_id}", user="bob"
            )
            bob_patch = self._call(
                self._app(),
                "PATCH",
                f"/api/mcp/{mcp_id}",
                user="bob",
                json={"display_name": "改坏"},
            )
            bob_delete = self._call(
                self._app(),
                "DELETE",
                f"/api/mcp/{mcp_id}",
                user="bob",
            )
            bob_install = self._call(
                self._app(),
                "POST",
                "/api/hub/mcp/local/cards/card-1/install",
                user="bob",
                json={"name": "m1"},
            )
            admin_list = self._call(
                self._app(), "GET", "/api/mcps", user="admin"
            )
        self.assertEqual(installed.status_code, 201)
        self.assertEqual(installed.json()["id"], mcp_id)
        self.assertEqual(bob_list.json()["total"], 0)
        self.assertEqual(bob_get.status_code, 403)
        self.assertEqual(bob_patch.status_code, 403)
        self.assertEqual(bob_delete.status_code, 403)
        self.assertEqual(bob_install.status_code, 201)
        self.assertEqual(admin_list.json()["total"], 2)


if __name__ == "__main__":
    unittest.main()
