"""知识空间目录网关配置模块。

读取 ``tool_config.yaml`` 的 ``cross_search_space`` 节点（原平台
``queryPageKnSpace.do`` / ``queryCategorysByPage.do`` 网关）。
"""
from __future__ import annotations

from dataclasses import dataclass

from . import base as _base
from .base import expand_env_vars, float_or, yaml_section


@dataclass
class KnowledgeSpaceConfig:
    """知识空间目录查询配置。"""

    api_url: str = ""
    personal_category_api_url: str = ""
    timeout: float = 20.0

    @classmethod
    def from_yaml(cls) -> "KnowledgeSpaceConfig":
        data = _base.load_config_yaml()
        section = expand_env_vars(yaml_section(data, ["cross_search_space"]))
        return cls(
            api_url=str(section.get("api_url") or ""),
            personal_category_api_url=str(
                section.get("personal_category_api_url") or ""
            ),
            timeout=float_or(
                None,
                section.get("timeout")
                if section.get("timeout") is not None
                else 20.0,
            ),
        )


def get_knowledge_space_config() -> KnowledgeSpaceConfig:
    """返回知识空间目录网关配置（每次读取最新 YAML / 环境值）。"""
    return KnowledgeSpaceConfig.from_yaml()


__all__ = ["KnowledgeSpaceConfig", "get_knowledge_space_config"]
