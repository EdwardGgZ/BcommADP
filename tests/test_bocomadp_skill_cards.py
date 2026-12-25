"""技能 Hub 卡片分页契约测试（不依赖真实 SDK）。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from bocomadp.config import SdkAdapterSettings
from bocomadp.products import tools
from bocomadp.sdk.manage_client import ManageClient


class _Request:
    def __init__(self, login_name: str = "oa_alice") -> None:
        self.state = SimpleNamespace(
            user=SimpleNamespace(user_id=login_name, login_name=login_name)
        )


def _envelope(names: list[str], total: int) -> dict:
    return {
        "RSP_HEAD": {"TRAN_SUCCESS": "1"},
        "RSP_BODY": {
            "result": {
                "list": [{"name": name, "displayName": name} for name in names],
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
            result = asyncio.run(
                tools.list_skill_cards(
                    "local", _Request(), q="", page=2, size=2
                )
            )

        client.list_skill_hub.assert_awaited_once_with(
            {"keyword": "", "page": 2, "size": 2}, login_name="oa_alice"
        )
        self.assertEqual([c["cardId"] for c in result["items"]], ["b", "c"])
        self.assertEqual(result["total"], 12)

    def test_label_and_sort_forwarded_to_sdk(self):
        client = MagicMock()
        client.list_skill_hub = AsyncMock(return_value=_envelope(["a"], 1))
        with patch.object(tools, "get_backend", return_value="sdk"), patch.object(
            tools, "_client", return_value=client
        ):
            asyncio.run(
                tools.list_skill_cards(
                    "local",
                    _Request(),
                    label="hot,official",
                    sort="downloads",
                )
            )

        client.list_skill_hub.assert_awaited_once_with(
            {
                "keyword": "",
                "page": 1,
                "size": 20,
                "labelSlugs": "hot,official",
                "sort": "downloads",
            },
            login_name="oa_alice",
        )

    def test_upstream_business_failure_is_exposed_as_degraded(self):
        client = MagicMock()
        client.list_skill_hub = AsyncMock(
            return_value={
                "RSP_HEAD": {"TRAN_SUCCESS": "0", "TRAN_MSG": "上游鉴权失败"},
                "RSP_BODY": {"error": "BIZ-0001"},
            }
        )
        with patch.object(tools, "get_backend", return_value="sdk"), patch.object(
            tools, "_client", return_value=client
        ):
            result = asyncio.run(tools.list_skill_cards("local", _Request()))

        self.assertEqual(result["items"], [])
        self.assertTrue(result["degraded"])
        self.assertIn("上游鉴权失败", result["detail"])

    def test_hub_id_is_local_for_both_backends(self):
        with patch.object(tools, "get_backend", return_value="sdk"):
            hubs = asyncio.run(tools.list_skill_hubs())
        self.assertEqual([hub["hubId"] for hub in hubs], ["local"])

    def test_page_is_clamped_to_positive(self):
        client = MagicMock()
        client.list_skill_hub = AsyncMock(
            return_value=_envelope(["a"], 1)
        )
        with patch.object(tools, "get_backend", return_value="sdk"), patch.object(
            tools, "_client", return_value=client
        ):
            asyncio.run(
                tools.list_skill_cards("local", _Request(), q="x", page=0, size=6)
            )

        client.list_skill_hub.assert_awaited_once_with(
            {"keyword": "x", "page": 1, "size": 6}, login_name="oa_alice"
        )

    def test_each_user_forwards_own_oa_login_name(self):
        client = MagicMock()
        client.list_skill_hub = AsyncMock(return_value=_envelope(["a"], 1))
        with patch.object(tools, "get_backend", return_value="sdk"), patch.object(
            tools, "_client", return_value=client
        ):
            asyncio.run(tools.list_skill_cards("local", _Request("oa_alice")))
            asyncio.run(tools.list_skill_cards("local", _Request("oa_bob")))

        self.assertEqual(
            [call.kwargs["login_name"] for call in client.list_skill_hub.await_args_list],
            ["oa_alice", "oa_bob"],
        )

    def test_manage_client_sends_per_user_skill_login_header(self):
        seen: list[str | None] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.headers.get("x-skill-login-name"))
            return httpx.Response(200, json={"RSP_HEAD": {"TRAN_SUCCESS": "1"}})

        async def run() -> None:
            transport = httpx.MockTransport(handler)
            async with httpx.AsyncClient(transport=transport) as http:
                client = ManageClient(
                    SdkAdapterSettings(base_url="http://sdk.test"), client=http
                )
                await client.list_skill_hub({"keyword": "a"}, login_name="oa_alice")
                await client.get_skill_hub_content(
                    {"name": "a"}, login_name="oa_bob"
                )
                await client.download_skill_hub(
                    {"name": "a"}, login_name="oa_carol"
                )

        asyncio.run(run())
        self.assertEqual(seen, ["oa_alice", "oa_bob", "oa_carol"])
