# -*- coding: utf-8 -*-
"""预警探针件：把运行期可观测点转成平台预警信号（零改 whl）。

采集三类信号（对应本期预警/告警需求）：

- **首 token 延迟**：``on_reply`` 计时到第一个内容事件（文本/数据/思考增量）；
- **loop 进度与超限**：读 ``agent.state.cur_iter`` 与 ``agent.react_config.max_iters``
  上报水位；``ReplyEndEvent.finished_reason == exceed_max_iters`` 记一次"达到最大 loop 次数"；
- **工具调用失败**：``on_acting`` 异常分支计数（记录后**原样抛出**，不吞业务异常）。

约束：

- 只发信号不做判断，判定与通知在平台 ``bocomadp.alerting`` 内完成；
- 全链路 fail-open：平台包不可用、信号写入失败都只记 debug 日志，
  绝不改变 Agent 行为（事件原样转发、异常原样抛出）；
- 与 ``trace_log`` 互不依赖，可单独启用。

启用方式：在 ``app_env`` 的 ``MIDDLEWARE_MODULES`` 追加
``middlewares.alert_probe``（1.3.5 registry 只认模块路径，参数内化在
``_DEFAULTS``，不再有 middlewares.yml）。
"""
import logging
import time
from typing import Any, AsyncGenerator, Callable

from agentscope.middleware import MiddlewareBase

logger = logging.getLogger("as")

#: 件标识（1.3.5 别名取模块路径末段，本常量仅作自检/文档）
MIDDLEWARE_NAME = "alert_probe"

_DEFAULTS: dict[str, Any] = {"enabled": True}

#: 视为"首 token"的内容事件类型（增量/起始块）
_CONTENT_EVENT_TYPES = frozenset(
    {
        "TEXT_BLOCK_START",
        "TEXT_BLOCK_DELTA",
        "DATA_BLOCK_START",
        "DATA_BLOCK_DELTA",
        "THINKING_BLOCK_START",
        "THINKING_BLOCK_DELTA",
    }
)
_EXCEED_MAX_ITERS = "exceed_max_iters"


def _signals() -> Any | None:
    """惰性取平台信号层；平台包不可用时返回 None（fail-open）。"""
    try:
        from bocomadp.alerting import signals

        return signals
    except Exception:  # noqa: BLE001 - 预警不可用不影响对话
        logger.debug("[AlertProbe] 平台信号层不可用，已跳过", exc_info=True)
        return None


class AlertProbeMiddleware(MiddlewareBase):
    """运行期预警信号采集件。"""

    def __init__(self, params: dict, ctx: Any = None) -> None:
        merged = {**_DEFAULTS, **(params or {})}
        self._enabled = bool(merged["enabled"])
        self._agent_code = str(getattr(ctx, "agent_code", "") or "").strip()
        self._session_id = str(getattr(ctx, "session_id", "") or "").strip()
        self._scope = f"agent:{self._agent_code}" if self._agent_code else "global"

    # ── 信号发射（全部 fail-open）────────────────────────────────
    def _counter(self, kind: str, *, scope: str = "") -> None:
        if not self._enabled:
            return
        module = _signals()
        if module is None:
            return
        try:
            module.emit_counter(kind, scope=scope or self._scope)
        except Exception:  # noqa: BLE001
            logger.debug("[AlertProbe] 计数信号发送失败 kind=%s", kind, exc_info=True)

    def _gauge(self, kind: str, value: float) -> None:
        if not self._enabled:
            return
        module = _signals()
        if module is None:
            return
        try:
            module.emit_gauge(kind, value, scope=self._scope)
        except Exception:  # noqa: BLE001
            logger.debug("[AlertProbe] 水位信号发送失败 kind=%s", kind, exc_info=True)

    def _emit_loop_progress(self, agent: Any) -> None:
        """上报 loop 进度水位（cur_iter ÷ max_iters）。"""
        module = _signals()
        if module is None or not self._enabled:
            return
        try:
            state = getattr(agent, "state", None)
            react_config = getattr(agent, "react_config", None)
            cur_iter = int(getattr(state, "cur_iter", 0) or 0)
            max_iters = int(getattr(react_config, "max_iters", 0) or 0)
        except Exception:  # noqa: BLE001 - 读不到就当数据不可用
            return
        if max_iters <= 0:
            return
        self._gauge(module.KIND_LOOP_UTILIZATION, cur_iter / max_iters)

    def _inspect_event(self, item: Any) -> tuple[bool, bool]:
        """检查事件：返回 ``(是否为内容事件, 是否触及最大 loop 次数)``。

        SDK 超限时会同时发出 ``ExceedMaxItersEvent`` 与 ``ReplyEndEvent``，
        由 :meth:`on_reply` 按 reply 去重，保证一次超限只计一次。
        """
        event_type = str(getattr(item, "type", "") or "")
        reason = getattr(item, "finished_reason", "")
        reason_text = str(getattr(reason, "value", reason) or "")
        exceeded = (
            reason_text == _EXCEED_MAX_ITERS or event_type == "EXCEED_MAX_ITERS"
        )
        return event_type in _CONTENT_EVENT_TYPES, exceeded

    # ── 钩子 ───────────────────────────────────────────────────
    async def on_reply(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Callable[..., AsyncGenerator],
    ) -> AsyncGenerator:
        started = time.monotonic()
        first_token_done = False
        loop_exceeded_reported = False
        # 每个 reply 只上报一次 loop 进度，避免流式增量逐事件打 Redis
        self._emit_loop_progress(agent)
        try:
            async for item in next_handler(**input_kwargs):
                is_content, is_exceeded = self._inspect_event(item)
                if is_exceeded and not loop_exceeded_reported:
                    loop_exceeded_reported = True
                    module = _signals()
                    if module is not None:
                        self._counter(module.KIND_LOOP_EXCEEDED)
                if is_content and not first_token_done:
                    first_token_done = True
                    module = _signals()
                    if module is not None:
                        self._gauge(
                            module.KIND_FIRST_TOKEN_LATENCY_MS,
                            (time.monotonic() - started) * 1000.0,
                        )
                yield item
        except Exception:  # noqa: BLE001 - 观测件不吞业务异常
            raise

    async def on_model_call(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Callable[..., Any],
    ) -> Any:
        # 每次模型调用对应一轮推理-行动，上报当前 loop 进度（gauge 取窗口最大值）。
        self._emit_loop_progress(agent)
        return await next_handler(**input_kwargs)

    async def on_acting(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Callable[..., AsyncGenerator],
    ) -> AsyncGenerator:
        tool_call = input_kwargs.get("tool_call")
        tool_name = str(getattr(tool_call, "name", "") or "?")
        try:
            async for item in next_handler(**input_kwargs):
                yield item
        except Exception as exc:  # noqa: BLE001 - 记录后原样抛出
            module = _signals()
            if module is not None:
                self._counter(
                    module.KIND_TOOL_CALL_FAILED,
                    scope=f"{self._scope}:tool:{tool_name}",
                )
            logger.debug(
                "[AlertProbe] 工具失败已上报 tool=%s err=%s", tool_name, exc
            )
            raise

    async def get_middleware_key(self) -> str:
        return f"alert_probe:{self._agent_code}:{self._session_id}"


def validate_params(params: dict) -> None:
    """启动期自检：参数写错直接启动失败，不留到请求期才发现没采到信号。"""
    merged = {**_DEFAULTS, **(params or {})}
    if not isinstance(merged["enabled"], bool):
        raise ValueError("params.enabled 必须是布尔值")


def build(ctx: Any, params: dict | None = None) -> AlertProbeMiddleware:
    """工厂：1.3.5 registry 只传 ctx，参数内化在 _DEFAULTS。"""
    return AlertProbeMiddleware(_DEFAULTS if params is None else params, ctx=ctx)
