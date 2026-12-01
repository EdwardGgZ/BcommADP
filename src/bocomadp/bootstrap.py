"""平台入口共享自检。

SDK 的 `create_app()` 内部已按铁律调用 `patch_toolkit()`，且在 lifespan
启动步骤中注册 AgentFactory。因此：
- `ensure_patch_ready()` 在 import 阶段调用，保证兼容层先于业务代码加载；
- `assert_agent_factories()` 在应用启动后（或自定义装配完成）调用，断言工厂非空。

所有入口复用本模块，避免内联重复逻辑。
"""

from __future__ import annotations

import logging

logger = logging.getLogger("bocomadp.bootstrap")


def ensure_patch_ready() -> None:
    """确保 SDK 兼容层已加载。失败时抛 RuntimeError。"""
    try:
        from bocomagent.common.toolkit_compat import patch_toolkit
    except ImportError as exc:  # pragma: no cover - 运行环境才会触发
        raise RuntimeError(
            "bocomagent SDK 未安装；请先安装冻结的 bocomagent==1.1.4"
        ) from exc
    patch_toolkit()


def assert_agent_factories() -> int:
    """断言 Agent 工厂已注册，返回工厂数量。失败时抛 RuntimeError。"""
    try:
        from bocomagent.executor.factory.agent_pool import get_agent_pool
    except ImportError as exc:  # pragma: no cover - 取决于 SDK 版本
        raise RuntimeError("bocomagent AgentPool 不可用，无法完成装配自检") from exc

    count = get_agent_pool().size()
    if count <= 0:
        raise RuntimeError("agent_factories 为空：SDK 装配自检失败")
    logger.info("SDK 自检通过：agent_factories=%d", count)
    return count


def ensure_sdk_ready() -> None:
    """兼容旧调用：仅保证 patch 已加载。

    工厂断言由 `assert_agent_factories()` 在启动后单独执行，避免 lifespan
    尚未注册工厂时误判为空。
    """
    ensure_patch_ready()
