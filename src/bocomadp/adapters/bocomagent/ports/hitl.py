"""``HitlStatusPort`` 的 bocomagent 实现。

HITL 属于框架内部装配能力，未暴露 HTTP 接口；平台只在工具权限判定时
读取"该 tool_call 是否已被确认执行"这一状态。取不到一律按未确认处理。
"""

from __future__ import annotations


class BocomAgentHitlStatus:
    """基于 SDK HITL 存储的状态查询。"""

    def enabled(self) -> bool:
        try:
            from bocomagent.executor.process.stream_outcome import hitl_enabled

            return bool(hitl_enabled())
        except Exception:  # noqa: BLE001 - 包缺失/未装配按未启用处理
            return False

    async def pending_status(self, tool_call_id: str) -> str:
        if not tool_call_id:
            return ""
        try:
            from bocomagent.hitl.store import get_pending_store

            item = await get_pending_store().get(tool_call_id)
        except Exception:  # noqa: BLE001 - 未装配/存储异常按未确认处理
            return ""
        return str(getattr(item, "status", "") or "")
