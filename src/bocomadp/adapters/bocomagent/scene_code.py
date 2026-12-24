"""请求级 E-LLM 场景码上下文。

平台会话入口已解析出当前运行目标（智能体/编排）时，把目标场景码写入
ContextVar；SDK 的 E-LLM key provider 在每次模型调用前读取该值，使主对话
模型与内部角色共用同一场景码。未命中上下文时仍回落 SDK 自身解析结果：
智能体配置场景码 > 全局 ``ELLM_SCENE_CODE``。
"""

from __future__ import annotations

from contextvars import ContextVar, Token

_CURRENT_SCENE_CODE: ContextVar[str] = ContextVar(
    "bocomadp_llm_scene_code", default=""
)


def bind_current_scene_code(scene_code: str) -> Token:
    """绑定当前请求生效的 E-LLM 场景码。"""
    return _CURRENT_SCENE_CODE.set(str(scene_code or "").strip())


def reset_current_scene_code(token: Token) -> None:
    _CURRENT_SCENE_CODE.reset(token)


def current_scene_code() -> str:
    """返回当前请求绑定的场景码；未绑定返回空串。"""
    return _CURRENT_SCENE_CODE.get()


def sdk_agent_scene_code(agent_code: str) -> str:
    """读取 SDK 运行态快照中智能体配置的场景码。"""
    code = str(agent_code or "").strip()
    if not code:
        return ""
    try:
        from bocomagent.providers.llm.agent_model_view import get_agent_scene_code

        return str(get_agent_scene_code(code) or "").strip()
    except Exception:  # noqa: BLE001 - 快照未就绪按未配置处理
        return ""


async def resolve_target_scene_code(
    target_type: str, target_code: str
) -> str:
    """解析智能体/编排目标的场景码；未配置返回空串。

    编排以自身配置的统一场景码为准：配一个，所有成员模型调用通用；
    未配置时由 E-LLM provider 回落全局 ``ELLM_SCENE_CODE``，不取成员场景码。
    """
    from .concurrency.concurrency_target import TARGET_AGENT, TARGET_ORCHESTRATION
    from ...scenarios import UNSCOPED_SCENE

    if target_type == TARGET_AGENT:
        return sdk_agent_scene_code(target_code)

    if target_type == TARGET_ORCHESTRATION:
        try:
            from ...products.store import get_product_repository

            rows = await get_product_repository().list(
                "orchestration_owners",
                filters={"intent_type": target_code},
            )
        except Exception:  # noqa: BLE001 - 仓储异常按未配置处理
            return ""
        scene_code = (
            str(rows[0].get("scene_code") or "").strip() if rows else ""
        )
        if scene_code and scene_code != UNSCOPED_SCENE:
            return scene_code
    return ""
