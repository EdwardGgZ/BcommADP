"""``SessionContextPort`` 的 bocomagent 实现。

运行期工具与中间件需要从当前请求会话上下文识别操作人；SDK 在 gateway
入口把服务端权威的 ``user_id`` / ``session_id`` 写入 ContextVar，这里
只做读取与匿名归一化，不缓存、不跨请求复用。
"""

from __future__ import annotations


class BocomAgentSessionContext:
    """读取 SDK 当前协程的会话参数。"""

    @staticmethod
    def _params() -> dict[str, str]:
        from bocomagent.common.core.session_context import get_session_params

        return get_session_params()

    def user_id(self) -> str:
        raw = str(self._params().get("user_id") or "").strip()
        if raw.lower() in ("", "anonymous"):
            return ""
        return raw

    def session_id(self) -> str:
        return str(self._params().get("session_id") or "").strip()
