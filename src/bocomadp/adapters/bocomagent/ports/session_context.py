"""``SessionContextPort`` 的 bocomagent 实现。

运行期工具与中间件需要从当前请求会话上下文识别操作人；SDK 在 gateway
入口把服务端权威的 ``user_id`` / ``session_id`` 写入 ContextVar，这里
只做读取与匿名归一化，不缓存、不跨请求复用。
"""

from __future__ import annotations

from typing import Any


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

    def login_name(self) -> str:
        raw = str(self._params().get("login_name") or "").strip()
        if raw.lower() in ("", "anonymous"):
            return ""
        return raw

    def session_id(self) -> str:
        return str(self._params().get("session_id") or "").strip()

    def request_agent_code(self) -> str:
        try:
            from bocomagent.common.core.request_agent import get_request_agent

            return str(get_request_agent() or "").strip()
        except Exception:  # noqa: BLE001 - 上下文不可用时返回空
            return ""

    def params(self) -> dict[str, str]:
        return self._params()


def register_session_auth_provider() -> None:
    """把请求级 guwpToken 与 custom_params 透传到 SDK 会话参数。"""
    from bocomagent.common.core.session_context import (
        PassthroughProvider,
        default_registry,
    )

    if getattr(default_registry, "_adp_auth_provider", False):
        return

    class _SessionToolParamProvider:
        def resolve(
            self, *, request=None, current_user=None, session_id=None, **kwargs
        ):
            params: dict[str, str] = {}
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
            if token:
                params["guwp_token"] = token

            import json

            user_context = kwargs.get("user_context")
            custom: dict[str, Any] = {}
            if isinstance(user_context, dict):
                raw_custom = user_context.get("custom_params")
                if isinstance(raw_custom, str) and raw_custom.strip():
                    try:
                        parsed = json.loads(raw_custom)
                    except (ValueError, TypeError):
                        parsed = {}
                    if isinstance(parsed, dict):
                        custom.update(parsed)
                elif isinstance(raw_custom, dict):
                    custom.update(raw_custom)
                for key in (
                    "tools_param",
                    "usableTools",
                    "requestId",
                    "vector_search_switch",
                    "personal_search_switch",
                    "personalKnowledgeSearch",
                ):
                    if key in user_context and key not in custom:
                        custom[key] = user_context[key]
            user_code = ""
            if current_user is not None:
                user_code = str(getattr(current_user, "user_id", "") or "")
            if user_code:
                custom["userCode"] = user_code
            elif request is not None:
                # 平台直连管理入口（?User=）：入口守卫 require_authenticated 认可该身份，
                # 但 SDK 对 ?User= 按匿名处理，这里用专用参数把直连用户传给平台侧工具，
                # 使排障助手的工具鉴权与入口守卫口径一致，且不改写 SDK 的 user_id 语义。
                direct_user = str(
                    getattr(request, "query_params", {}).get("User") or ""
                ).strip()
                if direct_user and direct_user.lower() != "anonymous":
                    params["adp_direct_user"] = direct_user
            if session_id:
                custom.setdefault("thread_id", str(session_id))
            if custom:
                params["custom_params"] = json.dumps(custom, ensure_ascii=False)

            login_name = ""
            if current_user is not None:
                login_name = str(
                    getattr(current_user, "login_name", "") or ""
                ).strip()
            if not login_name and request is not None:
                principal = getattr(
                    getattr(request, "state", None), "user", None
                )
                login_name = str(
                    getattr(principal, "login_name", "") or ""
                ).strip()
            if login_name and login_name.lower() != "anonymous":
                params["login_name"] = login_name
            return params

    provider = _SessionToolParamProvider()
    providers = getattr(default_registry, "_providers", None)
    if isinstance(providers, list):
        # 平台 provider 提供可信主体字段（login_name / guwp_token），必须排在
        # 客户端透传 Provider 之前，避免 user_context 同名键在 first-wins
        # 合并策略下覆盖服务端权威值。
        for index, existing in enumerate(providers):
            if isinstance(existing, PassthroughProvider):
                providers.insert(index, provider)
                break
        else:
            providers.append(provider)
    else:
        default_registry.register(provider)
    setattr(default_registry, "_adp_auth_provider", True)
