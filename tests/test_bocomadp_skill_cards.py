"""技能 Hub 卡片分页契约测试（不依赖真实 SDK）。"""

from __future__ import annotations

import asyncio
from unittest import TestCase
from unittest.mock import AsyncMock, MagicMock, patch

from bocomadp.products import tools


def _envelope(names: list[str], total: int) -> dict:
    return {
        "RSP_HEAD": {"TRAN_SUCCESS": "1"},
        "RSP_BODY": {
            "result": {
                "list": [{"skillCode": name, "displayName": name} for name in names],
                "pageCond": {"total": total},
            }
        },
    }


class SkillCardPaginationTests(TestCase):
    def test_page_and_size_forwarded_to_sdk(self):
        client = MagicMock()
        client.list_skill_hub = AsyncMock(
            return_value=_envelope(["b", "c"], 12)
        )
        with patch.object(tools, "get_backend", return_value="sdk"), patch.object(
            tools, "_client", return_value=client
        ):
            result = asyncio.run(tools.list_skill_cards("local", q="", page=2, size=2))

        client.list_skill_hub.assert_awaited_once_with(
            {"keyword": "", "page": 2, "size": 2}
        )
        self.assertEqual([c["cardId"] for c in result["items"]], ["b", "c"])
        self.assertEqual(result["total"], 12)

    def test_page_is_clamped_to_positive(self):
        client = MagicMock()
        client.list_skill_hub = AsyncMock(
            return_value=_envelope(["a"], 1)
        )
        with patch.object(tools, "get_backend", return_value="sdk"), patch.object(
            tools, "_client", return_value=client
        ):
            asyncio.run(tools.list_skill_cards("local", q="x", page=0, size=6))

        client.list_skill_hub.assert_awaited_once_with(
            {"keyword": "x", "page": 1, "size": 6}
        )
