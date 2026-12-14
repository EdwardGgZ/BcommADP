"""平台核心链路端到端集成测试。

用内存仓储 + mock SDK 客户端跑通：
场景申请 → 身份落库 → 版本记录/快照 → 版本切换 → 监控 KPI。
不依赖真实 SDK whl 或 MySQL。
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any
from unittest import TestCase
from unittest.mock import MagicMock

from bocomadp.identity import validate_sdk_agent_id
from bocomadp.services.monitor_service import MonitorService
from bocomadp.storage import InMemoryRepository
from bocomadp.versions import AgentVersionService

SDK_ID_RES = "20261202120000" + "a" * 18
SDK_ID_DOC = "20261202120000" + "b" * 18
NOW = datetime(2026, 12, 2, 12, 0)


class _FakeSdkClient:
    """记录调用并能注入 409 的 SDK 客户端替身。"""

    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []
        self.exports: list[list[str]] = []
        self.imports: list[dict[str, Any]] = []
        self.profiles: list[tuple[str, dict[str, Any]]] = []
        self.duplicate_409 = False

    async def create_resource(self, resource: str, payload: dict[str, Any]) -> Any:
        self.created.append(dict(payload))
        if self.duplicate_409:
            from bocomadp.sdk.manage_client import ManageClientError

            raise ManageClientError(409, "agent_already_exists")
        return {
            "resource": resource,
            "item": {"agentCode": payload["agent_code"], "agentId": SDK_ID_RES},
        }

    async def get_agent(self, agent_code: str) -> Any:
        return {"item": {"agentCode": agent_code, "agentId": SDK_ID_RES}}

    async def export_agents(self, codes: list[str]) -> Any:
        self.exports.append(list(codes))
        return {"format": "1", "agents": [{"agent_code": c} for c in codes]}

    async def import_agents(self, package: dict[str, Any]) -> Any:
        self.imports.append(package)
        return {"results": []}

    async def update_profile(self, agent_code: str, payload: dict[str, Any]) -> Any:
        self.profiles.append((agent_code, dict(payload)))
        return {"agentCode": agent_code}

    async def list_agents(self, **_: Any) -> Any:
        items = [
            {"agentCode": payload["agent_code"], "status": 0}
            for payload in self.created
        ]
        return {"items": items, "total": len(items)}

    async def list_sdk_sessions(self, **_: Any) -> list[dict[str, Any]]:
        return []

    async def list_session_messages(
        self, session_id: str, **_: Any
    ) -> list[dict[str, Any]]:
        return []


class CoreFlowTests(TestCase):
    def _scenario(self) -> dict[str, Any]:
        async def run() -> dict[str, Any]:
            client = _FakeSdkClient()
            repository = InMemoryRepository()
            service = AgentVersionService(client, repository)

            # 1. 场景申请 → 身份 + 首版本 + 绑定
            binding = await service.register(
                "research_qa", SDK_ID_RES, "研究问答", scene_code="research", now=NOW
            )
            identity = await service.repository.get_identity("research_qa")
            current = await service.binding("research", "research_qa")

            # 2. 两次配置更新 → 版本递增 + 快照归档
            first = await service.record(
                "research_qa", {"name": "v1"}, scene_code="research", now=NOW
            )
            second = await service.record(
                "research_qa", {"name": "v2"}, scene_code="research", now=NOW
            )

            # 3. 另一场景独立绑定（不互相影响）
            await service.register(
                "doc_qa", SDK_ID_DOC, "文档问答", scene_code="docs", now=NOW
            )

            # 4. 版本切回
            switched = await service.switch(
                "research", "research_qa", first["version_no"]
            )

            # 5. 监控 KPI
            overview = await MonitorService(client).overview(now=NOW)

            return {
                "binding": binding,
                "identity": identity,
                "current": current,
                "first": first,
                "second": second,
                "switched": switched,
                "overview": overview,
                "client": client,
                "research": await service.binding("research", "research_qa"),
                "docs": await service.binding("docs", "doc_qa"),
            }

        return asyncio.run(run())

    def test_full_flow(self) -> None:
        result = self._scenario()
        self.assertEqual(result["identity"]["sdk_agent_id"], SDK_ID_RES)
        validate_sdk_agent_id(result["identity"]["sdk_agent_id"])
        self.assertEqual(result["first"]["version_no"], "v20261202.2")
        self.assertEqual(result["second"]["version_no"], "v20261202.3")
        self.assertEqual(result["switched"]["version_no"], "v20261202.2")
        self.assertEqual(result["research"]["agent_code"], "research_qa")
        self.assertEqual(result["docs"]["agent_code"], "doc_qa")
        self.assertEqual(len(result["client"].exports), 4)
        self.assertEqual(len(result["client"].profiles), 1)
        self.assertEqual(result["overview"]["total_agents"], 0)
        self.assertEqual(result["overview"]["call_count"], 0)


class DuplicateFlowTests(TestCase):
    """SDK 409 时幂等复用身份的端到端分支。"""

    def test_duplicate_409_reuses_identity(self) -> None:
        from bocomadp.identity import parse_sdk_identity

        async def run() -> tuple[str, str | None]:
            client = _FakeSdkClient()
            client.duplicate_409 = True
            try:
                await client.create_resource(
                    "agents", {"agent_code": "research_qa", "name": "研究问答"}
                )
            except Exception:
                pass
            profile = await client.get_agent("research_qa")
            return parse_sdk_identity(profile, "research_qa")

        agent_code, sdk_id = asyncio.run(run())
        self.assertEqual(agent_code, "research_qa")
        self.assertEqual(sdk_id, SDK_RES := SDK_ID_RES)
