"""``RuntimeConfigPort`` 的 bocomagent 实现。

读取 SDK 已加载的环境配置，供平台侧复用（如 FAQ 检索地址），
避免业务模块直接依赖框架的 settings 单例。
"""

from __future__ import annotations


class BocomAgentRuntimeConfig:
    """基于 SDK settings 的运行态配置。"""

    def faq_api_base_url(self) -> str:
        from bocomagent.common.config import settings

        return str(settings.FAQ_API_BASE_URL or "")
