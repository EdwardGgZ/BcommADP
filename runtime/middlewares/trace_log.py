# -*- coding: utf-8 -*-
"""示例件：打印模型调用与工具执行的耗时。

它同时是"加件零改 whl"的验证件：本模块只依赖三条通用协议
（``MIDDLEWARE_NAME`` / ``build`` / ``validate_params``），whl 侧没有一行
代码知道 ``trace_log``、``level``、``log_start`` 的存在。

启用方式（零改 whl）：在 ``app_env`` 的 ``MIDDLEWARE_MODULES`` 追加
``middlewares.trace_log``（1.3.5 registry 参数内化在 ``_DEFAULTS``，
不再有 middlewares.yml）。
"""
import inspect
import logging
import time
from typing import Any, AsyncGenerator, Callable

from agentscope.middleware import MiddlewareBase

logger = logging.getLogger("as")

#: 件标识（1.3.5 别名取模块路径末段，本常量仅作自检/文档）
MIDDLEWARE_NAME = "trace_log"

_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
}

_DEFAULTS = {"level": "INFO", "log_start": False}


class TraceLogMiddleware(MiddlewareBase):
    """在两个钩子上打一行耗时，不改变任何执行结果。

    异常语义自担：钩子内异常只记录日志后**原样 raise**，不吞业务异常——
    观测件把失败吞成成功，比不打日志危害更大。
    """

    def __init__(self, params: dict, ctx: Any = None) -> None:
        merged = {**_DEFAULTS, **(params or {})}
        self._level = _LEVELS[str(merged["level"]).upper()]
        self._log_start = bool(merged["log_start"])
        self._agent_code = str(getattr(ctx, "agent_code", "") or "?")
        self._user_id = str(getattr(ctx, "user_id", "") or "-")

    async def on_model_call(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Callable[..., Any],
    ) -> Any:
        if self._log_start:
            logger.log(
                self._level,
                "[TraceLog] agent=%s user=%s 开始模型调用",
                self._agent_code,
                self._user_id,
            )
        started = time.monotonic()
        try:
            result = await next_handler(**input_kwargs)
        except Exception as exc:  # noqa: BLE001 - 记录后原样抛出
            logger.log(
                self._level,
                "[TraceLog] agent=%s 模型调用异常 cost=%dms err=%s",
                self._agent_code,
                _elapsed_ms(started),
                exc,
            )
            raise

        # on_model_call 可能返回 ChatResponse，也可能返回异步生成器（流式）。
        # 流式必须原样转发，不能先攒完再吐，否则首字延迟会变成整段延迟。
        if inspect.isasyncgen(result):
            return self._wrap_stream(result, started)
        logger.log(
            self._level,
            "[TraceLog] agent=%s 模型调用完成 cost=%dms",
            self._agent_code,
            _elapsed_ms(started),
        )
        return result

    async def _wrap_stream(
        self, stream: AsyncGenerator, started: float
    ) -> AsyncGenerator:
        chunks = 0
        try:
            async for chunk in stream:
                chunks += 1
                yield chunk
        except Exception as exc:  # noqa: BLE001 - 记录后原样抛出
            logger.log(
                self._level,
                "[TraceLog] agent=%s 模型流式异常 cost=%dms chunks=%d err=%s",
                self._agent_code,
                _elapsed_ms(started),
                chunks,
                exc,
            )
            raise
        else:
            logger.log(
                self._level,
                "[TraceLog] agent=%s 模型流式完成 cost=%dms chunks=%d",
                self._agent_code,
                _elapsed_ms(started),
                chunks,
            )

    async def on_acting(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Callable[..., Any],
    ) -> AsyncGenerator:
        tool_call = input_kwargs.get("tool_call")
        tool_name = str(getattr(tool_call, "name", "") or "?")
        if self._log_start:
            logger.log(
                self._level,
                "[TraceLog] agent=%s user=%s 开始工具 tool=%s",
                self._agent_code,
                self._user_id,
                tool_name,
            )
        started = time.monotonic()
        chunks = 0
        try:
            async for item in next_handler(**input_kwargs):
                chunks += 1
                yield item
        except Exception as exc:  # noqa: BLE001 - 记录后原样抛出
            logger.log(
                self._level,
                "[TraceLog] agent=%s 工具失败 tool=%s cost=%dms err=%s",
                self._agent_code,
                tool_name,
                _elapsed_ms(started),
                exc,
            )
            raise
        else:
            logger.log(
                self._level,
                "[TraceLog] agent=%s 工具完成 tool=%s cost=%dms chunks=%d",
                self._agent_code,
                tool_name,
                _elapsed_ms(started),
                chunks,
            )

    async def get_middleware_key(self) -> str:
        return f"trace_log:{self._agent_code}"


def validate_params(params: dict) -> None:
    """启动期自检：参数写错直接启动失败，不留到请求期才发现日志没打出来。"""
    merged = {**_DEFAULTS, **(params or {})}
    level = str(merged["level"]).upper()
    if level not in _LEVELS:
        raise ValueError(
            f"params.level 只接受 {sorted(_LEVELS)}，当前为 {level!r}"
        )
    if not isinstance(merged["log_start"], bool):
        raise ValueError("params.log_start 必须是布尔值")


def build(ctx: Any, params: dict | None = None) -> TraceLogMiddleware:
    """工厂：1.3.5 registry 只传 ctx，参数内化在 _DEFAULTS。"""
    return TraceLogMiddleware(_DEFAULTS if params is None else params, ctx=ctx)


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
