"""智能体版本域单元测试（不依赖 SDK/网络）。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock

from bocomadp.versions import (
    AgentVersionService,
    VersionError,
    VersionStore,
    next_version,
)
from bocomadp.storage import InMemoryRepository


class VersionNumberTests(TestCase):
    def test_same_day_increments(self) -> None:
        now = datetime(2026, 12, 2, 10, 0)
        self.assertEqual(next_version([], now=now), "v20261202.1")
        self.assertEqual(
            next_version(["v20261202.1", "v20261202.2"], now=now), "v20261202.3"
        )

    def test_cross_day_resets(self) -> None:
        now = datetime(2026, 12, 3, 10, 0)
        self.assertEqual(
            next_version(["v20261202.1", "v20261202.7"], now=now), "v20261203.1"
        )

    def test_ignores_invalid_or_other_day(self) -> None:
        now = datetime(2026, 12, 2, 10, 0)
        self.assertEqual(
            next_version(["bad", "v20261201.9", "v20261202.abc"], now=now),
            "v20261202.1",
        )


class VersionStoreTests(TestCase):
    """旧 JSON 存储兼容测试（本地过渡路径）。"""

    def test_add_and_list(self) -> None:
        with TemporaryDirectory() as tmp:
            store = VersionStore(Path(tmp) / "versions.json")
            now = datetime(2026, 12, 2, 10, 0)
            first = store.add("agent-1", {"name": "a"}, scene_code="s1", now=now)
            second = store.add("agent-1", {"name": "b"}, scene_code="s1", now=now)
            self.assertEqual(first["version_no"], "v20261202.1")
            self.assertEqual(second["version_no"], "v20261202.2")
            self.assertEqual(len(store.list_versions("agent-1")), 2)

    def test_get_missing_raises(self) -> None:
        with TemporaryDirectory() as tmp:
            store = VersionStore(Path(tmp) / "versions.json")
            with self.assertRaises(VersionError):
                store.get_version("agent-1", "v20261202.1")

    def test_attach_package(self) -> None:
        with TemporaryDirectory() as tmp:
            store = VersionStore(Path(tmp) / "versions.json")
            record = store.add("agent-1", {}, scene_code="s1")
            store.attach_package("agent-1", record["version_no"], {"format": "1"})
            self.assertEqual(
                store.get_version("agent-1", record["version_no"])["package"],
                {"format": "1"},
            )


class VersionServiceTests(TestCase):
    SDK_ID = "20261202120000" + "a" * 18
    NOW = datetime(2026, 12, 2, 12, 0)

    def _service(self) -> AgentVersionService:
        client = MagicMock()
        client.export_agents = MagicMock(
            side_effect=lambda ids: asyncio.sleep(
                0,
                result={
                    "format_version": 1,
                    "agents": [{"agent_code": code} for code in ids],
                },
            )
        )
        client.import_agents = MagicMock(
            side_effect=lambda pkg: asyncio.sleep(0, result={"results": []})
        )
        client.update_profile = MagicMock(
            side_effect=lambda code, payload: asyncio.sleep(0, result={})
        )
        return AgentVersionService(client, InMemoryRepository())

    def test_register_binds_identity_and_version(self) -> None:
        async def scenario() -> tuple[dict, dict | None, dict | None]:
            service = self._service()
            binding = await service.register(
                "research_qa", self.SDK_ID, "问答", scene_code="s1", now=self.NOW
            )
            identity = await service.repository.get_identity("research_qa")
            version = await service.repository.get_version(
                "research_qa", binding["version_no"]
            )
            return binding, identity, version

        binding, identity, version = asyncio.run(scenario())
        self.assertEqual(binding["version_no"], "v20261202.1")
        self.assertEqual(identity["sdk_agent_id"], self.SDK_ID)
        self.assertEqual(version["scene_code"], "s1")

    def test_record_binds_scene_version(self) -> None:
        async def scenario() -> tuple[dict, dict]:
            service = self._service()
            await service.register(
                "research_qa", self.SDK_ID, "问答", scene_code="s1", now=self.NOW
            )
            record = await service.record(
                "research_qa", {"name": "a"}, scene_code="s1", now=self.NOW
            )
            return record, await service.binding("s1", "research_qa")

        record, binding = asyncio.run(scenario())
        self.assertEqual(binding["version_no"], record["version_no"])
        self.assertEqual(binding["agent_code"], "research_qa")

    def test_switch_updates_only_target_scene(self) -> None:
        async def scenario() -> tuple[dict, dict]:
            service = self._service()
            await service.register(
                "agent-1", self.SDK_ID, "a", scene_code="s1", now=self.NOW
            )
            snapshot = await service.record(
                "agent-1", {"name": "a"}, scene_code="s1", now=self.NOW
            )
            await service.record("agent-1", {"name": "b"}, scene_code="s1", now=self.NOW)
            await service.register(
                "agent-2",
                "20261202120000" + "b" * 18,
                "b",
                scene_code="s2",
                now=self.NOW,
            )
            updated = await service.switch("s1", "agent-1", snapshot["version_no"])
            return updated, await service.binding("s2", "agent-2")

        updated, other = asyncio.run(scenario())
        self.assertEqual(updated["version_no"], "v20261202.2")
        self.assertEqual(other["agent_code"], "agent-2")

    def test_scene_holds_independent_bindings_per_agent(self) -> None:
        async def scenario() -> list[dict]:
            service = self._service()
            await service.register(
                "qa", self.SDK_ID, "问答", scene_code="s1", now=self.NOW
            )
            qa_v1 = (await service.binding("s1", "qa"))["version_no"]
            await service.record("qa", {"name": "b"}, scene_code="s1", now=self.NOW)
            await service.register(
                "doc",
                "20261202120000" + "b" * 18,
                "文档",
                scene_code="s1",
                now=self.NOW,
            )
            # 切换 doc 的首版本，不应影响 qa 仍处于第二版
            await service.switch("s1", "doc", "v20261202.1")
            self.assertEqual(qa_v1, "v20261202.1")
            return await service.current("s1")

        bindings = asyncio.run(scenario())
        by_agent = {item["agent_code"]: item["version_no"] for item in bindings}
        self.assertEqual(len(bindings), 2)
        self.assertEqual(by_agent["qa"], "v20261202.2")
        self.assertEqual(by_agent["doc"], "v20261202.1")

    def test_switch_missing_version_raises(self) -> None:
        async def scenario() -> None:
            await self._service().switch("s1", "agent-1", "v20261202.9")

        with self.assertRaises(VersionError):
            asyncio.run(scenario())

    def test_publish_creates_first_version_in_unscoped_scene(self) -> None:
        from bocomadp.scenarios import UNSCOPED_SCENE

        async def scenario() -> tuple[dict, dict | None, str]:
            service = self._state_service()
            version = await service.publish_approved(
                "new_agent", scene_code=UNSCOPED_SCENE, now=self.NOW
            )
            binding = await service.binding(UNSCOPED_SCENE, "new_agent")
            return version, binding, await service.published_version_no("new_agent")

        version, binding, pointer = asyncio.run(scenario())
        self.assertEqual(version["version_no"], "v20261202.1")
        self.assertEqual(version["scene_code"], UNSCOPED_SCENE)
        self.assertEqual(pointer, "v20261202.1")
        self.assertEqual(binding["version_no"], "v20261202.1")

    def test_scene_versions_include_unscoped_agents(self) -> None:
        from bocomadp.scenarios import UNSCOPED_SCENE

        async def scenario() -> list[dict]:
            service = self._service()
            await service.register(
                "unscoped_agent", self.SDK_ID, "公共助手",
                scene_code=UNSCOPED_SCENE, now=self.NOW,
            )
            await service.register(
                "scene_agent",
                "20261202120000" + "d" * 18,
                "场景助手",
                scene_code="P2024146",
                now=self.NOW,
            )
            return await service.list_scene_versions("P2024146")

        items = asyncio.run(scenario())
        by_code = {item["agent_code"]: item for item in items}
        self.assertIn("unscoped_agent", by_code)
        self.assertIn("scene_agent", by_code)
        for item in items:
            self.assertEqual(
                item["version_display"],
                f"{item['agent_code']}@{item['version_no']}",
            )

    def _state_service(self) -> AgentVersionService:
        client = MagicMock()
        client.export_agents = MagicMock(
            side_effect=lambda ids: asyncio.sleep(
                0,
                result={
                    "format_version": 1,
                    "agents": [{"agent_code": code} for code in ids],
                },
            )
        )
        client.import_agents = MagicMock(
            side_effect=lambda pkg: asyncio.sleep(0, result={"results": []})
        )
        client.update_profile = MagicMock(
            side_effect=lambda code, payload: asyncio.sleep(0, result={})
        )
        client.get_agent = MagicMock(
            side_effect=lambda code: asyncio.sleep(
                0,
                result={
                    "item": {
                        "agentCode": code,
                        "agentId": self.SDK_ID,
                        "agentName": "问答",
                    }
                },
            )
        )
        return AgentVersionService(client, InMemoryRepository())

    def test_is_debug_state_compares_sdk_config_with_published_snapshot(self) -> None:
        async def scenario() -> tuple[bool, bool, bool]:
            service = self._state_service()
            before = await service.is_debug_state("research_qa")
            await service.publish_approved(
                "research_qa", scene_code="s1", now=self.NOW
            )
            matching = await service.is_debug_state("research_qa")
            service.client.export_agents = MagicMock(
                side_effect=lambda ids: asyncio.sleep(
                    0,
                    result={"format_version": 1, "agents": [
                        {"agent_code": code, "system_prompt": "changed"}
                        for code in ids
                    ]},
                )
            )
            changed = await service.is_debug_state("research_qa")
            return before, matching, changed

        before, matching, changed = asyncio.run(scenario())
        self.assertFalse(before)
        self.assertFalse(matching)
        self.assertTrue(changed)

    def test_record_sdk_state_is_publish_only_entry(self) -> None:
        """record_sdk_state 仅由发布审批调用，配置变更不再产生版本。"""
        async def scenario() -> list[dict]:
            service = self._state_service()
            await service.publish_approved(
                "research_qa", scene_code="s1", now=self.NOW
            )
            return await service.list_versions("research_qa")

        versions = asyncio.run(scenario())
        self.assertEqual([item["version_no"] for item in versions], ["v20261202.1"])
        self.assertTrue(versions[0]["published"])

    def test_list_scene_versions_across_agents(self) -> None:
        async def scenario() -> list[dict]:
            service = self._state_service()
            await service.register(
                "agent-a", self.SDK_ID, "a", scene_code="s1", now=self.NOW
            )
            await service.register(
                "agent-b", "20261202120000" + "b" * 18, "b", scene_code="s1",
                now=self.NOW,
            )
            await service.register(
                "agent-c", "20261202120000" + "c" * 18, "c", scene_code="s2",
                now=self.NOW,
            )
            return await service.list_scene_versions("s1")

        items = asyncio.run(scenario())
        self.assertEqual(len(items), 2)
        self.assertEqual(
            {item["agent_code"] for item in items}, {"agent-a", "agent-b"}
        )

    def test_publish_approved_creates_first_published_version(self) -> None:
        async def scenario() -> tuple[list[dict], str, str]:
            service = self._state_service()
            published = await service.publish_approved(
                "research_qa", scene_code="s1", now=self.NOW
            )
            versions = await service.list_versions("research_qa")
            return (
                versions,
                published["version_no"],
                await service.published_version_no("research_qa"),
            )

        versions, published_no, pointer = asyncio.run(scenario())
        self.assertEqual(published_no, "v20261202.1")
        self.assertEqual(pointer, "v20261202.1")
        self.assertEqual(len(versions), 1)
        self.assertTrue(versions[0]["published"])

    def test_republish_keeps_history_and_marks_new_published(self) -> None:
        async def scenario() -> tuple[list[dict], str]:
            service = self._state_service()
            await service.publish_approved(
                "research_qa", scene_code="s1", now=self.NOW
            )
            second = await service.publish_approved(
                "research_qa", scene_code="s1", now=self.NOW
            )
            return await service.list_versions("research_qa"), second["version_no"]

        versions, published_no = asyncio.run(scenario())
        self.assertEqual(published_no, "v20261202.2")
        self.assertEqual(len(versions), 2)
        self.assertTrue(versions[-1]["published"])
        self.assertFalse(versions[0]["published"])

    def test_dev_switch_keeps_published_pointer(self) -> None:
        async def scenario() -> tuple[str, str, str]:
            service = self._state_service()
            first = await service.register(
                "research_qa", self.SDK_ID, "问答", scene_code="s1", now=self.NOW
            )
            second = await service.record(
                "research_qa", {"name": "new"}, scene_code="s1", now=self.NOW
            )
            await service.repository.mark_version_published(
                "research_qa", second["version_no"]
            )
            await service.switch("s1", "research_qa", first["version_no"])
            active = await service.active_version_no("research_qa", "s1")
            published = await service.published_version_no("research_qa")
            await service.switch(
                "s1", "research_qa", second["version_no"], publish=True
            )
            return active, published, await service.published_version_no("research_qa")

        active, published, after_ops = asyncio.run(scenario())
        self.assertEqual(active, "v20261202.1")
        self.assertEqual(published, "v20261202.2")
        self.assertEqual(after_ops, "v20261202.2")

    def test_snapshot_payload_contains_tools_skills_and_local_tools(self) -> None:
        async def scenario() -> tuple[dict, dict]:
            service = self._state_service()
            snapshot = {
                "agent_code": "research_qa",
                "agent_name": "问答",
                "local_tools": ["contact_search"],
                "skills": [{"skill_code": "skill-creator"}],
                "tools": [{"tool_code": "inlineMCPgateway1", "tool_filter": None}],
                "config_json": {"workspace": {"enabled": True}},
            }
            service.client.export_agents = MagicMock(
                side_effect=lambda ids: asyncio.sleep(
                    0,
                    result={"format_version": 1, "agents": [snapshot]},
                )
            )
            record = await service.publish_approved(
                "research_qa", scene_code="s1", now=self.NOW
            )
            stored = await service.repository.get_version(
                "research_qa", record["version_no"]
            )
            await service.switch(
                "s1", "research_qa", record["version_no"]
            )
            payload = service.client.update_profile.call_args.args[1]
            return stored or {}, payload

        stored, payload = asyncio.run(scenario())
        self.assertEqual(stored["payload"]["local_tools"], ["contact_search"])
        self.assertEqual(
            stored["payload"]["skills"], [{"skill_code": "skill-creator"}]
        )
        self.assertEqual(payload["local_tools"], ["contact_search"])
        self.assertEqual(payload["skills"], ["skill-creator"])
        self.assertEqual(payload["tools"][0]["tool_code"], "inlineMCPgateway1")
