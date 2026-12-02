"""智能体版本域单元测试（不依赖 SDK/网络）。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock

from bocomadp.scenarios import SceneRegistry
from bocomadp.versions import (
    AgentVersionService,
    VersionError,
    VersionStore,
    next_version,
)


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
    def _service(self, tmp: str) -> AgentVersionService:
        client = MagicMock()
        client.export_agents = MagicMock(
            side_effect=lambda ids: asyncio.sleep(0, result={"agents": list(ids)})
        )
        client.import_agents = MagicMock(
            side_effect=lambda pkg: asyncio.sleep(0, result={"results": []})
        )
        return AgentVersionService(
            client,
            VersionStore(Path(tmp) / "versions.json"),
            SceneRegistry(Path(tmp) / "scenes.json"),
        )

    def test_record_binds_scene_version(self) -> None:
        with TemporaryDirectory() as tmp:
            service = self._service(tmp)
            record = asyncio.run(
                service.record("agent-1", {"name": "a"}, scene_code="s1")
            )
            binding = service.current("s1")
            self.assertIsNotNone(binding)
            self.assertEqual(binding["version_no"], record["version_no"])
            self.assertEqual(binding["agent_id"], "agent-1")

    def test_switch_updates_only_target_scene(self) -> None:
        with TemporaryDirectory() as tmp:
            service = self._service(tmp)
            first = asyncio.run(
                service.record("agent-1", {"name": "a"}, scene_code="s1")
            )
            asyncio.run(service.record("agent-1", {"name": "b"}, scene_code="s1"))
            asyncio.run(
                service.record("agent-2", {"name": "other"}, scene_code="s2")
            )
            updated = asyncio.run(
                service.switch("s1", "agent-1", first["version_no"])
            )
            self.assertEqual(updated["version_no"], first["version_no"])
            self.assertEqual(service.current("s2")["agent_id"], "agent-2")
