"""技能/工具绑定服务单元测试。

绑定写走 ``agents/{code}/profile`` 全量覆盖，以触发 SDK 运行态热更新；
测试按「GET profile → PUT profile」的实际调用序列断言。
"""

from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

import httpx

from bocomadp import (
    ManageClient,
    SdkAdapterSettings,
    SkillService,
    ToolService,
)

SETTINGS = SdkAdapterSettings(base_url="http://sdk.test")
PROFILE_URL = "http://sdk.test/api/manage/agents/agent-1/profile"
LOCAL_TOOLS_URL = "http://sdk.test/api/manage/local-tools"

Call = tuple[str, str, dict[str, Any] | None]


def _profile_handler(
    profile: dict[str, Any], calls: list[Call]
) -> Any:
    """GET 返回当前 profile，PUT 覆盖并记录。"""

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content) if request.content else None
        calls.append((request.method, str(request.url), payload))
        if request.method == "GET":
            return httpx.Response(200, json=profile)
        profile.update(payload or {})
        return httpx.Response(200, json={"ok": True})

    return handler


class TestBindingServices(unittest.TestCase):
    def test_skill_bind_then_unbind_rewrites_profile(self) -> None:
        calls: list[Call] = []
        profile: dict[str, Any] = {"skills": [], "tools": []}

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    _profile_handler(profile, calls)
                )
            ) as http_client:
                service = SkillService(ManageClient(SETTINGS, http_client))
                await service.bind("agent-1", "skill-a", "技能A")
                await service.unbind("agent-1", "skill-a")

        asyncio.run(run())

        self.assertEqual(
            calls,
            [
                ("GET", PROFILE_URL, None),
                ("PUT", PROFILE_URL, {"skills": ["skill-a"]}),
                ("GET", PROFILE_URL, None),
                ("PUT", PROFILE_URL, {"skills": []}),
            ],
        )

    def test_tool_bind_writes_profile_with_filter(self) -> None:
        calls: list[Call] = []
        profile: dict[str, Any] = {"skills": [], "tools": []}

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    _profile_handler(profile, calls)
                )
            ) as http_client:
                service = ToolService(ManageClient(SETTINGS, http_client))
                await service.bind(
                    "agent-1",
                    "mcp-a",
                    "工具A",
                    {"tools": ["search"]},
                )

        asyncio.run(run())

        self.assertEqual(
            calls,
            [
                ("GET", LOCAL_TOOLS_URL, None),
                ("GET", PROFILE_URL, None),
                (
                    "PUT",
                    PROFILE_URL,
                    {
                        "tools": [
                            {
                                "tool_code": "mcp-a",
                                "tool_filter": {"tools": ["search"]},
                            }
                        ]
                    },
                ),
            ],
        )


if __name__ == "__main__":
    unittest.main()
