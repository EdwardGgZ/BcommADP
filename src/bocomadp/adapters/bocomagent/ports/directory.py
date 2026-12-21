"""``AgentDirectoryPort`` 的 bocomagent 进程内实现。

启动期（``config.snapshot`` 之前）HTTP 服务尚未就绪，只能走 SDK 同进程
store。运行期跨进程场景应改用 ``bocomadp.sdk.manage_client`` 的 HTTP 实现。
"""

from __future__ import annotations

from typing import Any


class BocomAgentDirectory:
    """基于 SDK 管理态 store 的 Agent 目录。"""

    async def get_profile(self, agent_code: str) -> dict[str, Any] | None:
        from bocomagent.manage.service.store import get_agent_profile

        return await get_agent_profile(agent_code)

    async def save_profile(
        self,
        agent_code: str,
        payload: dict[str, Any],
        *,
        operator: str = "bocomadp",
    ) -> None:
        from bocomagent.manage.service.store import save_agent_profile

        await save_agent_profile(agent_code, dict(payload), operator=operator)
