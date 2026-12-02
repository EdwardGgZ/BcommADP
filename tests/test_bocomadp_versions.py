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
            side_effect=lambda ids: asyncio.sleep(0, result={"agents": list(ids)})
        )
        client.import_agents = MagicMock(
            side_effect=lambda pkg: asyncio.sleep(0, result={"results": []})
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
            return record, await service.current("s1")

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
            return updated, await service.current("s2")

        updated, other = asyncio.run(scenario())
        self.assertEqual(updated["version_no"], "v20261202.2")
        self.assertEqual(other["agent_code"], "agent-2")

    def test_switch_missing_version_raises(self) -> None:
        async def scenario() -> None:
            await self._service().switch("s1", "agent-1", "v20261202.9")

        with self.assertRaises(VersionError):
            asyncio.run(scenario())
