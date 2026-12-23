"""run 期间置 workspace 活跃标记，防止被 sweeper 过早回收。

移植自原平台 ``middleware/slot_release.py``，按 SDK 1.3.1 调整 workspace
获取方式：原平台的 ``agent.offloader`` 就是 workspace，而 SDK 1.3.1 的
``agent.offloader`` 是 ``RedisContextOffloader``，workspace 由 toolkit
闭包持有、不挂在 Agent 上。本件改为从已移植 manager 的会话缓存按
session_id 查询 workspace（见 ``workspace_k8s.get_session_workspace``）。

run 全程 ``set_run_active(True)`` 并周期 ``refresh_active()``：

- 超 TTL 的长 run 不被 sweeper close 拆 backend；
- 池 Pod 活跃信号持续刷新，不被误判"全池闲置"回收；
- ``finally`` 在中断 / HITL 挂起 / 正常结束时复位标记并取消心跳。

非 K8s 后端、未初始化 manager、无匹配 workspace 时全部降级为 no-op。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncGenerator

from agentscope.middleware import MiddlewareBase

logger = logging.getLogger("bocomadp.adapters.slot_release")


class SlotReleaseMiddleware(MiddlewareBase):
    """run 期间置 workspace 活跃标记，结束复位（见模块 docstring）。"""

    def __init__(self, session_id: str) -> None:
        self._session_id = session_id

    async def on_reply(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Any,
    ) -> AsyncGenerator:
        """包住整个 reply 循环：进入置 busy，退出（含中断）清理。"""
        ws = self._workspace()
        heartbeat = self._spawn_heartbeat(ws)
        try:
            self._mark_run_active(ws, True)
            await self._refresh_active(ws)
            async for item in next_handler(**input_kwargs):
                yield item
        finally:
            await self._stop_heartbeat(heartbeat)
            await self._refresh_active(ws)
            self._mark_run_active(ws, False)

    def _workspace(self) -> Any | None:
        from .workspace_k8s import get_session_workspace

        try:
            return get_session_workspace(self._session_id)
        except Exception:  # noqa: BLE001 - 查询失败降级为无保护，不阻断 run
            logger.warning(
                "SlotReleaseMiddleware: resolve workspace failed (session=%r)",
                self._session_id,
                exc_info=True,
            )
            return None

    def _mark_run_active(self, ws: Any, active: bool) -> None:
        if ws is None:
            return
        set_active = getattr(ws, "set_run_active", None)
        if set_active is None:
            return
        try:
            set_active(active)
        except Exception:  # noqa: BLE001
            logger.warning(
                "SlotReleaseMiddleware: mark run-active=%s failed (session=%r)",
                active,
                self._session_id,
                exc_info=True,
            )

    async def _refresh_active(self, ws: Any) -> None:
        # 槽位账本活跃时间：多副本下由账本 sweeper 判定超时，run 心跳需同时
        # 刷新账本，否则长 run 会被其他副本误回收。
        try:
            from ..session_slot.session_slot_workspace import (
                touch_session_slot,
            )

            await touch_session_slot(self._session_id)
        except Exception:  # noqa: BLE001 - 槽位保活失败不阻断 run
            logger.warning(
                "SlotReleaseMiddleware: touch slot ledger failed (session=%r)",
                self._session_id,
                exc_info=True,
            )
        if ws is None:
            return
        refresh = getattr(ws, "refresh_active", None)
        if refresh is None:
            return
        try:
            await refresh()
        except Exception:  # noqa: BLE001
            logger.warning(
                "SlotReleaseMiddleware: refresh_active failed (session=%r)",
                self._session_id,
                exc_info=True,
            )

    def _spawn_heartbeat(self, ws: Any) -> Any | None:
        if ws is None:
            return None
        refresh = getattr(ws, "refresh_active", None)
        if refresh is None:
            return None
        interval = getattr(ws, "refresh_heartbeat_interval", 0.0)
        if not interval or interval <= 0:
            return None
        return asyncio.create_task(self._heartbeat_loop(refresh, interval))

    async def _heartbeat_loop(self, refresh: Any, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await refresh()
            except Exception:  # noqa: BLE001
                logger.warning(
                    "SlotReleaseMiddleware: heartbeat refresh failed "
                    "(session=%r)",
                    self._session_id,
                    exc_info=True,
                )

    async def _stop_heartbeat(self, task: Any | None) -> None:
        if task is None:
            return
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
