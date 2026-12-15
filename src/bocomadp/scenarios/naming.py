"""单套配置下的场景命名约定校验。

所有场景 Agent 共用 BAGENT_CONFIG_DIR/agents.yml，使用 <scene>_<name>
前缀规避同名覆盖；版本号由平台管理，不写入 agent_code。
"""

from __future__ import annotations

import re
import secrets

AGENT_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
SCENE_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_]*$")
# 与平台 agent_code 校验一致：首字符字母数字，总长不超过 100。
AGENT_CODE_MAX_LENGTH = 100

# 无归属作用域：未绑定 ELLM 场景码的智能体没有业务归属，其版本可被
# 任意场景绑定。它不是「公共智能体」，公开可见性由市场审核决定。
# ELLM 场景码形如 P2024146，不会与该保留值冲突。
UNSCOPED_SCENE = "unscoped"


class NamingError(ValueError):
    """场景命名不符合约定。"""


def normalize_scene_code(value: str | None) -> str:
    """规范化统一场景码；空值归入无归属作用域。"""
    scene_code = str(value or "").strip()
    if not scene_code:
        return UNSCOPED_SCENE
    if not SCENE_CODE_PATTERN.fullmatch(scene_code):
        raise NamingError(f"illegal scene_code: {scene_code}")
    return scene_code


def scene_agent_code(scene_code: str, name: str) -> str:
    """生成场景内唯一的 agent_code。

    scene_code 允许 ELLM 场景码形态（字母/数字/下划线，如 P2024146、
    deep_research、unscoped），不再限定小写开头，以便直接用统一场景码。
    """
    if not SCENE_CODE_PATTERN.fullmatch(scene_code):
        raise NamingError(f"illegal scene_code: {scene_code}")
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        raise NamingError(f"illegal agent name: {name}")
    code = f"{scene_code}_{name}"
    if not AGENT_CODE_PATTERN.fullmatch(code):
        raise NamingError(f"illegal agent_code: {code}")
    return code


def generated_agent_code(name: str, scene_code: str) -> str:
    """按统一场景码生成可读 agent_code。

    名称含可用 ASCII 段时取 ``<scene>_<slug>``；中文等无 ASCII 名称退回
    ``<scene>_<随机后缀>``，保证编码稳定可读且不因转写歧义产生冲突。
    """
    normalized_scene = normalize_scene_code(scene_code)
    slug = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")
    if slug:
        candidate = f"{normalized_scene}_{slug}"
        if len(candidate) <= AGENT_CODE_MAX_LENGTH and AGENT_CODE_PATTERN.fullmatch(
            candidate
        ):
            return candidate
    return f"{normalized_scene}_{secrets.token_hex(4)}"


def assert_no_version_suffix(agent_code: str) -> None:
    """禁止用 agent_code 后缀承载版本语义。"""
    if re.search(r"__v\d+$", agent_code):
        raise NamingError(
            f"version suffix in agent_code is forbidden: {agent_code}"
        )
