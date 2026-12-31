"""SDK 边界约束：业务代码不得绕过适配层直连 bocomagent。

平台对 SDK 的进程内调用必须收敛在 ``bocomadp.adapters.bocomagent``；
其余模块只依赖 ``bocomadp.sdk.ports`` 的协议与 ``bocomadp.adapters`` 的门面。
这样更换框架时，只需注册新适配器并切换配置，业务代码不动。

注：``runtime/main.py`` 是装配入口、``runtime/tools``、``runtime/plugins``
是框架扩展点，天然依赖框架 API，不纳入本约束。``runtime/middlewares``
虽然也是框架扩展点，但其端口获取已收敛到 ``bocomadp.adapters`` 门面。
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = REPO_ROOT / "src" / "bocomadp"
ADAPTER_ROOT = PACKAGE_ROOT / "adapters"
FRAMEWORK_ROOT = ADAPTER_ROOT / "bocomagent"
MIDDLEWARE_ROOT = REPO_ROOT / "runtime" / "middlewares"

# 端口工厂门面：业务层必须经 ``bocomadp.adapters`` 获取，不得绑定具体框架子包。
FACADE_FACTORIES = frozenset(
    {
        "get_agent_directory",
        "get_agent_config_policy",
        "get_runtime_config",
        "get_runtime_sync",
        "get_hitl_status",
        "get_user_org",
        "get_runtime_tools",
        "get_session_context",
        "get_skill_hub",
        "get_workspace_files",
        "get_bootstrap",
        "register_session_auth_provider",
    }
)


def _is_adapter(path: Path) -> bool:
    return path.parent == FRAMEWORK_ROOT or FRAMEWORK_ROOT in path.parents


def _absolute_module(path: Path, node: ast.ImportFrom) -> str:
    """解析 ``ImportFrom`` 指向的绝对模块名（支持相对导入）。"""
    if node.level == 0:
        return node.module or ""
    src_root = PACKAGE_ROOT.parent if PACKAGE_ROOT in path.parents else REPO_ROOT
    base = list(path.parent.relative_to(src_root).parts)
    # level=1 表示当前包，level=N 向上回退 N-1 级。
    if node.level > 1:
        base = base[: -(node.level - 1)]
    return ".".join([*base, *( [node.module] if node.module else [] )])


def _violations(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    rel = path.relative_to(PACKAGE_ROOT)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "bocomagent" or alias.name.startswith("bocomagent."):
                    found.append(f"{rel}:{node.lineno} import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = _absolute_module(path, node)
            if module == "bocomagent" or module.startswith("bocomagent."):
                found.append(f"{rel}:{node.lineno} from {module}")
    return found


def _facade_violations(path: Path, *, root: Path) -> list[str]:
    """检查是否绕过 ``bocomadp.adapters`` 门面直连具体框架端口工厂。"""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    rel = path.relative_to(root.parent)
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        if _absolute_module(path, node) != "bocomadp.adapters.bocomagent":
            continue
        for alias in node.names:
            if alias.name in FACADE_FACTORIES:
                found.append(
                    f"{rel}:{node.lineno} from bocomadp.adapters.bocomagent import {alias.name}"
                )
    return found


def test_business_code_does_not_import_sdk_directly() -> None:
    violations: list[str] = []
    for path in PACKAGE_ROOT.rglob("*.py"):
        if _is_adapter(path):
            continue
        violations.extend(_violations(path))
    assert not violations, "以下模块绕过适配层直连 SDK：\n" + "\n".join(violations)


def test_business_code_gets_ports_through_spi_facade() -> None:
    """业务层端口获取必须经 ``bocomadp.adapters`` 门面（并发/工作区/槽位子模块本轮豁免）。"""
    violations: list[str] = []
    for path in PACKAGE_ROOT.rglob("*.py"):
        if _is_adapter(path):
            continue
        violations.extend(_facade_violations(path, root=PACKAGE_ROOT))
    for path in MIDDLEWARE_ROOT.rglob("*.py"):
        violations.extend(_facade_violations(path, root=MIDDLEWARE_ROOT))
    assert not violations, "以下模块绕过 SPI 门面直连框架端口工厂：\n" + "\n".join(violations)
