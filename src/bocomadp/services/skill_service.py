"""平台侧技能服务。"""

from __future__ import annotations

from typing import Any

from ..ids import normalize_agent_id
from ..sdk.manage_client import ManageClient


class SkillService:
    """通过 manage 资源操作技能与 Agent 绑定。"""

    def __init__(self, client: ManageClient) -> None:
        self.client = client

    async def list_skills(self, keyword: str | None = None) -> Any:
        return await self.client.list_resources("skills", keyword=keyword)

    async def bind(
        self,
        agent_id: str,
        skill_code: str,
        skill_name: str | None = None,
    ) -> Any:
        return await self.client.bind_skill(
            normalize_agent_id(agent_id), skill_code, skill_name
        )

    async def unbind(self, agent_id: str, skill_code: str) -> Any:
        return await self.client.unbind_skill(
            normalize_agent_id(agent_id), skill_code
        )

    async def list_bound(self, agent_id: str) -> Any:
        return await self.client.list_resources(
            "agent-skills", keyword=normalize_agent_id(agent_id)
        )
