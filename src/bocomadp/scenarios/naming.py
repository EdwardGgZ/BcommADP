"""单套配置下的场景命名约定校验。

所有场景 Agent 共用 BAGENT_CONFIG_DIR/agents.yml，使用 <scene>_<name>
前缀规避同名覆盖；版本号由平台管理，不写入 agent_code。
"""

from __future__ import annotations

import re

AGENT_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


class NamingError(ValueError):
    """场景命名不符合约定。"""


def scene_agent_code(scene_code: str, name: str) -> str:
    """生成场景内唯一的 agent_code。"""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", scene_code):
        raise NamingError(f"illegal scene_code: {scene_code}")
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise NamingError(f"illegal agent name: {name}")
    code = f"{scene_code}_{name}"
    if not AGENT_CODE_PATTERN.fullmatch(code):
        raise NamingError(f"illegal agent_code: {code}")
    return code


def assert_no_version_suffix(agent_code: str) -> None:
    """禁止用 agent_code 后缀承载版本语义。"""
    if re.search(r"__v\d+$", agent_code):
        raise NamingError(
            f"version suffix in agent_code is forbidden: {agent_code}"
        )
