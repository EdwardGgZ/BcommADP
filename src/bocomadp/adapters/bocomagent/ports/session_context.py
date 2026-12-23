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

    def params(self) -> dict[str, str]:
        return self._params()


def register_session_auth_provider() -> None:
    """把请求级 guwpToken 透传到 SDK 会话参数，供企业工具认证头读取。"""
    from bocomagent.common.core.session_context import default_registry

    if getattr(default_registry, "_adp_auth_provider", False):
        return

    class _GuwpTokenProvider:
        def resolve(
            self, *, request=None, current_user=None, session_id=None, **kwargs
        ):
            token = ""
            if request is not None:
                state = getattr(request, "state", None)
                token = str(getattr(state, "guwp_token", "") or "")
                if not token:
                    headers = getattr(request, "headers", None)
                    if headers is not None:
                        token = str(
                            headers.get("guwp-token")
                            or headers.get("guwptoken")
                            or ""
                        )
            return {"guwp_token": token} if token else {}

    default_registry.register(_GuwpTokenProvider())
    setattr(default_registry, "_adp_auth_provider", True)
