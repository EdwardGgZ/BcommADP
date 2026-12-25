"""职责角色模型测试：admin 隐含、角色分配、兼容视图同步。"""

from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from identity_support import install_test_identity

from bocomadp.products import identity
from bocomadp.products.store import InMemoryProductRepository


def _run(scenario):
    """在单个事件循环内创建仓储并运行场景，避免 Lock 跨 loop 绑定。"""
    async def run():
        repo = InMemoryProductRepository()
        with patch.object(identity, "get_product_repository", return_value=repo):
            return await scenario()

    return asyncio.run(run())


class RoleModelTests(unittest.TestCase):
    def test_admin_implicitly_has_all_roles(self) -> None:
        async def scenario():
            await identity.ensure_default_roles()
            roles = await identity.user_roles("admin")
            return roles, await identity.has_role("admin", identity.ROLE_REVIEWER)

        roles, has_reviewer = _run(scenario)
        for role in identity.ALL_ROLES:
            self.assertIn(role, roles)
        self.assertTrue(has_reviewer)

    def test_reviewer_is_the_only_assignable_role(self) -> None:
        async def scenario():
            await identity.ensure_default_roles()
            await identity._set_role("alice", identity.ROLE_REVIEWER, add=True)
            return (
                await identity.has_role("alice", identity.ROLE_REVIEWER),
                await identity.has_role("alice", identity.ROLE_ADMIN),
            )

        has_reviewer, has_admin = _run(scenario)
        self.assertTrue(has_reviewer)
        self.assertFalse(has_admin)

    def test_legacy_reviewer_grant(self) -> None:
        async def scenario():
            await identity.ensure_default_roles()
            return await identity.is_reviewer("admin")

        self.assertTrue(_run(scenario))

    def test_set_reviewer_syncs_role_source(self) -> None:
        async def scenario():
            await identity.ensure_default_roles()
            await identity._sync_reviewer_role("bob", add=True)
            return await identity.has_role("bob", identity.ROLE_REVIEWER)

        self.assertTrue(_run(scenario))

    def test_remove_reviewer_syncs_role_source(self) -> None:
        async def scenario():
            await identity.ensure_default_roles()
            await identity._sync_reviewer_role("bob", add=True)
            await identity._sync_reviewer_role("bob", add=False)
            return await identity.has_role("bob", identity.ROLE_REVIEWER)

        self.assertFalse(_run(scenario))

    def test_unknown_user_has_no_role(self) -> None:
        async def scenario():
            await identity.ensure_default_roles()
            return await identity.user_roles("nobody")

        self.assertEqual(_run(scenario), ["user"])

    def test_default_admin_and_bootstrap_admin_are_seeded(self) -> None:
        async def scenario():
            with patch.dict(os.environ, {"BOCOMADP_BOOTSTRAP_ADMIN": "zhenggong"}):
                await identity.ensure_default_roles()
                await identity.ensure_default_roles()
                return (
                    await identity.user_roles("admin"),
                    await identity.user_roles("zhenggong"),
                    await identity._stored_roles("admin"),
                )

        admin_roles, bootstrap_roles, stored = _run(scenario)
        self.assertEqual(admin_roles, list(identity.ALL_ROLES))
        self.assertEqual(bootstrap_roles, list(identity.ALL_ROLES))
        self.assertIn(identity.ROLE_ADMIN, stored)


class RoleApiTests(unittest.TestCase):
    def _run(self, scenario):
        async def run():
            repo = InMemoryProductRepository()
            app = FastAPI()
            install_test_identity(app)
            app.include_router(identity.router)
            with patch.object(identity, "get_product_repository", return_value=repo):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://test",
                ) as client:
                    return await scenario(client, repo)

        return asyncio.run(run())

    def test_login_registers_new_user_and_candidate_search_finds_it(self) -> None:
        async def scenario(client, repo):
            resp = await client.get(
                "/api/agent/market/my-role", headers={"X-User-ID": "newbie"}
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["roles"], ["user"])
            users = await repo.list("users", filters={"user_id": "newbie"})
            self.assertEqual(len(users), 1)

            headers = {"X-User-ID": "admin"}
            listing = await client.get("/api/agent/roles", headers=headers)
            self.assertEqual(listing.status_code, 200)
            by_code = {row["user_code"]: row for row in listing.json()["items"]}
            self.assertNotIn("newbie", by_code)
            self.assertEqual(by_code["admin"]["role"], "admin")

            candidates = await client.get(
                "/api/agent/roles/candidates",
                headers=headers,
                params={"keyword": "newb"},
            )
            self.assertEqual(candidates.status_code, 200)
            found = [row for row in candidates.json()["items"] if row["user_code"] == "newbie"]
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["role"], "user")

            empty = await client.get(
                "/api/agent/roles/candidates", headers=headers, params={"keyword": ""}
            )
            self.assertEqual(empty.json()["items"], [])

        self._run(scenario)

    def test_assign_single_identity_and_clear_roles(self) -> None:
        async def scenario(client, repo):
            headers = {"X-User-ID": "admin"}
            resp = await client.put(
                "/api/agent/roles/u1",
                headers=headers,
                json={"roles": ["reviewer"]},
            )
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json()["role"], "reviewer")

            both = await client.put(
                "/api/agent/roles/u1",
                headers=headers,
                json={"roles": ["admin", "reviewer"]},
            )
            self.assertEqual(both.status_code, 422)

            ordinary = await client.put(
                "/api/agent/roles/u2",
                headers=headers,
                json={"roles": []},
            )
            self.assertEqual(ordinary.status_code, 200)
            self.assertEqual(ordinary.json()["role"], "user")
            self.assertTrue(
                await repo.list("users", filters={"user_id": "u2"})
            )

            cleared = await client.delete(
                "/api/agent/roles/u1", headers=headers
            )
            self.assertEqual(cleared.status_code, 200)
            self.assertEqual(await identity.user_roles("u1"), ["user"])
            self.assertTrue(
                await repo.list("users", filters={"user_id": "u1"})
            )

        self._run(scenario)

    def test_admin_can_not_be_demoted_below_one(self) -> None:
        async def scenario(client, repo):
            headers = {"X-User-ID": "admin"}
            removed = await client.delete(
                "/api/agent/roles/admin", headers=headers
            )
            self.assertEqual(removed.status_code, 409)
            cleared = await client.put(
                "/api/agent/roles/admin",
                headers=headers,
                json={"roles": []},
            )
            self.assertEqual(cleared.status_code, 409)

        self._run(scenario)

    def test_only_admin_is_retained_and_other_admins_are_removable(self) -> None:
        async def scenario(client, repo):
            headers = {"X-User-ID": "admin"}
            promoted = await client.put(
                "/api/agent/roles/zhenggong",
                headers=headers,
                json={"roles": ["admin"]},
            )
            self.assertEqual(promoted.status_code, 200)

            demoted = await client.put(
                "/api/agent/roles/admin",
                headers=headers,
                json={"roles": ["reviewer"]},
            )
            self.assertEqual(demoted.status_code, 409)

            removed = await client.delete(
                "/api/agent/roles/zhenggong", headers=headers
            )
            self.assertEqual(removed.status_code, 200)
            self.assertEqual(
                await identity.user_roles("admin"), list(identity.ALL_ROLES)
            )
            self.assertEqual(await identity.user_roles("zhenggong"), ["user"])

        self._run(scenario)

    def test_query_user_login_kept_in_production(self) -> None:
        async def scenario(client, repo):
            roles = await client.get("/api/agent/roles?User=admin")
            self.assertEqual(roles.status_code, 200)
            self.assertIn(
                "admin", {row["user_code"] for row in roles.json()["items"]}
            )
            mine = await client.get("/api/agent/market/my-role?User=admin")
            self.assertEqual(mine.status_code, 200)
            self.assertEqual(mine.json()["userCode"], "admin")
            self.assertIn("admin", mine.json()["roles"])

            with patch.dict(os.environ, {"ENV": "prd"}):
                in_prd = await client.get("/api/agent/market/my-role?User=admin")
                self.assertEqual(in_prd.status_code, 200)
                self.assertEqual(in_prd.json()["userCode"], "admin")
                # guwpToken 解析出的可信主体优先于 ?User=
                trusted = await client.get(
                    "/api/agent/market/my-role?User=admin",
                    headers={"X-User-ID": "zhenggong"},
                )
                self.assertEqual(trusted.json()["userCode"], "zhenggong")

            unauthenticated = await client.get("/api/agent/market/my-role")
            self.assertEqual(unauthenticated.status_code, 401)

        self._run(scenario)

    def test_login_registration_fills_real_name_from_guwp(self) -> None:
        async def scenario(client, repo):
            profile = AsyncMock(
                return_value={"loginName": "real_login", "userName": "张三"}
            )
            with patch.object(
                identity, "_fetch_guwp_user_profile", new=profile
            ):
                response = await client.get(
                    "/api/agent/market/my-role",
                    headers={"X-User-ID": "u_real_code"},
                )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["loginName"], "real_login")
            self.assertEqual(response.json()["userName"], "张三")
            profile.assert_awaited_once_with("u_real_code")

        self._run(scenario)


if __name__ == "__main__":
    unittest.main()
