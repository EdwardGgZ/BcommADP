"""会话归档存储端口测试（本地目录实现，零外部依赖）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from bocomadp.adapters.bocomagent.session_slot.session_archive import (
    LocalDirArchiveStore,
    archive_key,
    safe_segment,
)


class SessionArchiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_put_get_list_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalDirArchiveStore(Path(tmp))
            key = archive_key(
                tenant="t", agent="agent-1", user="alice", session="s1"
            )
            await store.put(key, "inputs/a.txt", b"hello")
            await store.put(key, "outputs/result.txt", b"world")
            self.assertEqual(await store.get(key, "inputs/a.txt"), b"hello")
            self.assertEqual(
                await store.list(key),
                ["inputs/a.txt", "outputs/result.txt"],
            )
            await store.delete(key, "inputs/a.txt")
            self.assertEqual(await store.list(key), ["outputs/result.txt"])
            await store.delete_prefix(key)
            self.assertEqual(await store.list(key), [])

    async def test_missing_get_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalDirArchiveStore(Path(tmp))
            key = archive_key(
                tenant="t", agent="agent-1", user="alice", session="s1"
            )
            self.assertIsNone(await store.get(key, "nope.txt"))

    async def test_versioned_write_commit_and_abort_are_atomic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalDirArchiveStore(Path(tmp))
            key = archive_key(
                tenant="t", agent="agent-1", user="alice", session="s1"
            )
            await store.put(key, "outputs/old.txt", b"old")

            failed = await store.begin_write(key)
            await failed.put("outputs/new.txt", b"partial")
            await failed.abort()
            self.assertEqual(
                await store.list(key), ["outputs/old.txt"]
            )
            self.assertIsNone(await store.get(key, "outputs/new.txt"))
            self.assertEqual(
                await store.get(key, "outputs/old.txt"), b"old"
            )

            writer = await store.begin_write(key)
            await writer.put("outputs/a.txt", b"new-a")
            await writer.put("outputs/b.txt", b"new-b")
            await writer.commit()
            self.assertEqual(
                await store.list(key),
                ["outputs/a.txt", "outputs/b.txt"],
            )
            self.assertIsNone(await store.get(key, "outputs/old.txt"))
            self.assertEqual(
                await store.get(key, "outputs/a.txt"), b"new-a"
            )

    async def test_uncommitted_versions_are_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalDirArchiveStore(Path(tmp))
            key = archive_key(
                tenant="t", agent="agent-1", user="alice", session="s2"
            )
            first = await store.begin_write(key)
            second = await store.begin_write(key)
            await first.put("a.txt", b"first")
            await second.put("b.txt", b"second")
            await second.commit()
            await first.abort()
            self.assertEqual(await store.list(key), ["b.txt"])
            self.assertEqual(await store.get(key, "b.txt"), b"second")

    async def test_concurrent_commits_keep_each_other_versions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalDirArchiveStore(Path(tmp))
            key = archive_key(
                tenant="t", agent="agent-1", user="alice", session="s3"
            )
            first = await store.begin_write(key)
            second = await store.begin_write(key)
            await first.put("a.txt", b"first")
            await second.put("b.txt", b"second")
            await second.commit()
            await first.commit()
            self.assertEqual(await store.list(key), ["a.txt"])
            self.assertEqual(await store.get(key, "a.txt"), b"first")

    async def test_commit_cleanup_failure_keeps_published_version(self) -> None:
        class _CleanupFailingStore(LocalDirArchiveStore):
            def _delete_version(self, key: str, version_id: str) -> None:
                raise RuntimeError("cleanup failed")

        with tempfile.TemporaryDirectory() as tmp:
            store = _CleanupFailingStore(Path(tmp))
            key = archive_key(
                tenant="t", agent="agent-1", user="alice", session="s4"
            )
            await store.put(key, "old.txt", b"old")
            writer = await store.begin_write(key)
            await writer.put("new.txt", b"new")
            await writer.commit()
            self.assertEqual(await store.list(key), ["new.txt"])
            self.assertEqual(await store.get(key, "new.txt"), b"new")

    def test_archive_key_shape(self) -> None:
        self.assertEqual(
            archive_key(
                tenant="t", agent="agent-1", user="alice", session="s1"
            ),
            "t/agent-1/alice/s1",
        )

    def test_internal_agent_code_with_leading_underscore(self) -> None:
        self.assertEqual(safe_segment("_agent-creator"), "_agent-creator")
        self.assertEqual(
            archive_key(
                tenant="t",
                agent="_agent-creator",
                user="alice",
                session="s1",
            ),
            "t/_agent-creator/alice/s1",
        )

    def test_path_traversal_rejected(self) -> None:
        for bad in ("../etc", "a/b", "", "..", "a\\b", ".versions"):
            with self.assertRaises(ValueError):
                safe_segment(bad)


if __name__ == "__main__":
    unittest.main()
