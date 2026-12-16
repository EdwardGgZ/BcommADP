"""``RuntimeConfigPort`` 的 bocomagent 实现。

读取 SDK 已加载的环境配置，供平台侧复用（如 FAQ 检索地址、Workspace 开关），
避免业务模块直接依赖框架的 settings 单例。
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger("bocomadp.adapters.runtime_config")


def _parse_params(raw: str, name: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except (TypeError, json.JSONDecodeError) as exc:
        logger.warning("%s 不是合法 JSON 对象，已忽略: %s", name, exc)
        return {}
    if not isinstance(parsed, dict):
        logger.warning("%s 不是 JSON 对象，已忽略", name)
        return {}
    return parsed


class BocomAgentRuntimeConfig:
    """基于 SDK settings 的运行态配置。"""

    def faq_api_base_url(self) -> str:
        from bocomagent.common.config import settings

        return str(settings.FAQ_API_BASE_URL or "")

    def faq_params(self) -> dict[str, Any]:
        from bocomagent.common.config import settings

        return _parse_params(settings.FAQ_PARAMS, "FAQ_PARAMS")

    def faq_timeout(self) -> float:
        from bocomagent.common.config import settings

        return float(settings.FAQ_API_TIMEOUT)

    def knowledge_api_base_url(self) -> str:
        from bocomagent.common.config import settings

        return str(settings.KNOWLEDGE_API_BASE_URL or "")

    def knowledge_params(self) -> dict[str, Any]:
        from bocomagent.common.config import settings

        return _parse_params(settings.KNOWLEDGE_PARAMS, "KNOWLEDGE_PARAMS")

    def knowledge_timeout(self) -> float:
        from bocomagent.common.config import settings

        return float(settings.KNOWLEDGE_API_TIMEOUT)

    def workspace_enabled(self) -> bool:
        from bocomagent.common.config import settings

        return bool(settings.WORKSPACE_ENABLED)

    def oss_configured(self) -> bool:
        from bocomagent.common.config import settings

        return all(
            [
                settings.OSS_ACCESS_KEY_ID,
                settings.OSS_ACCESS_KEY_SECRET,
                settings.OSS_BUCKET_NAME,
            ]
        )
