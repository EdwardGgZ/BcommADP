"""槽位物理归属键的可读命名测试。"""

from __future__ import annotations

import unittest

from bocomadp.adapters.bocomagent.session_slot.naming import (
    pool_name_of,
    slot_index_of,
)


class SlotNamingTests(unittest.TestCase):
    def test_slot_owner_parses_index(self) -> None:
        self.assertEqual(slot_index_of("session-slot:9"), 9)
        self.assertEqual(slot_index_of("session-slot:0"), 0)

    def test_non_slot_owner_returns_none(self) -> None:
        self.assertIsNone(slot_index_of("alice::agent-1"))
        self.assertIsNone(slot_index_of("debug:bob"))
        self.assertIsNone(slot_index_of("session-slot:abc"))

    def test_slot_owner_uses_readable_name(self) -> None:
        self.assertEqual(
            pool_name_of("session-slot:9", hashed="deadbeef"), "slot-9"
        )

    def test_non_slot_owner_keeps_hash(self) -> None:
        self.assertEqual(
            pool_name_of("alice::agent-1", hashed="deadbeef"), "deadbeef"
        )


if __name__ == "__main__":
    unittest.main()
