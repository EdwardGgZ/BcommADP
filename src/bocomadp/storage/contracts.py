"""平台元数据仓储契约。

三张表在同一事务内提交：身份映射、场景绑定、版本快照。
SDK 的 HTTP 调用在事务外完成，失败由幂等重试兜底。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class PlatformRepository(Protocol):
    """平台元数据存储的最小契约。"""

    async def upsert_identity(
        self,
        agent_code: str,
        sdk_agent_id: str,
        name: str,
    ) -> dict[str, Any]: ...

    async def get_identity(self, agent_code: str) -> dict[str, Any] | None: ...

    async def get_binding(
        self, scene_code: str, agent_code: str
    ) -> dict[str, Any] | None: ...

    async def get_bindings(self, scene_code: str) -> list[dict[str, Any]]: ...

    async def bind_scene(
        self,
        scene_code: str,
        agent_code: str,
        version_no: str,
    ) -> dict[str, Any]: ...

    async def add_version(
        self,
        agent_code: str,
        version_no: str,
        scene_code: str,
        payload: dict[str, Any],
        now: datetime | None = None,
    ) -> dict[str, Any]: ...

    async def get_version(
        self, agent_code: str, version_no: str
    ) -> dict[str, Any] | None: ...

    async def list_versions(self, agent_code: str) -> list[dict[str, Any]]: ...

    async def list_all_versions(self) -> list[dict[str, Any]]: ...

    async def list_bindings(self) -> list[dict[str, Any]]: ...

    async def attach_package(
        self, agent_code: str, version_no: str, package: dict[str, Any]
    ) -> None: ...

    async def mark_version_published(
        self, agent_code: str, version_no: str
    ) -> None: ...

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...

    async def close(self) -> None: ...
