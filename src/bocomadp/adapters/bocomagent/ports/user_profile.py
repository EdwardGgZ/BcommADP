"""GUWP 用户资料查询适配：按 userCode 获取真实登录名与姓名。"""

from __future__ import annotations

import logging

logger = logging.getLogger("bocomadp.adapters.bocomagent.ports.user_profile")


async def fetch_guwp_user_profile(user_code: str) -> dict[str, str]:
    """查询 GUWP 用户资料；失败返回空字典，由调用方保留已有档案。"""
    from bocomagent.guwp import GuwpClient

    try:
        data = await GuwpClient().query_user_info(user_code=user_code)
    except Exception:  # noqa: BLE001 - 资料补全失败不阻断登录
        logger.warning(
            "guwp user profile lookup failed: user_code=%s",
            user_code,
            exc_info=True,
        )
        return {}
    if isinstance(data, list):
        data = next((item for item in data if isinstance(item, dict)), None)
    if not isinstance(data, dict):
        return {}
    return {
        "loginName": str(data.get("loginName") or "").strip(),
        "userName": str(data.get("userName") or "").strip(),
    }
