"""SDK 边界约束：业务代码不得绕过适配层直连 bocomagent。

平台对 SDK 的进程内调用必须收敛在 ``bocomadp.adapters.bocomagent``；
其余模块只依赖 ``bocomadp.sdk.ports`` 的协议。这样更换框架时，
只需替换适配器实现，业务代码不动。

注：``runtime/main.py`` 是装配入口、``runtime/middlewares``、``runtime/tools``、
``runtime/plugins`` 是框架扩展点，天然依赖框架 API，不纳入本约束。
"""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "bocomadp"
ADAPTER_ROOT = PACKAGE_ROOT / "adapters" / "bocomagent"


def _is_adapter(path: Path) -> bool:
    return path.parent == ADAPTER_ROOT or ADAPTER_ROOT in path.parents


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
            if node.level:
                continue
            module = node.module or ""
            if module == "bocomagent" or module.startswith("bocomagent."):
                found.append(f"{rel}:{node.lineno} from {module}")
    return found


def test_business_code_does_not_import_sdk_directly() -> None:
    violations: list[str] = []
    for path in PACKAGE_ROOT.rglob("*.py"):
        if _is_adapter(path):
            continue
        violations.extend(_violations(path))
    assert not violations, "以下模块绕过适配层直连 SDK：\n" + "\n".join(violations)
