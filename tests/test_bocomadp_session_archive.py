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

    def test_archive_key_shape(self) -> None:
        self.assertEqual(
            archive_key(
                tenant="t", agent="agent-1", user="alice", session="s1"
            ),
            "t/agent-1/alice/s1",
        )

    def test_path_traversal_rejected(self) -> None:
        for bad in ("../etc", "a/b", "", "..", "a\\b"):
            with self.assertRaises(ValueError):
                safe_segment(bad)


if __name__ == "__main__":
    unittest.main()
