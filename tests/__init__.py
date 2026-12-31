"""测试包入口：按运行态时序先注册 SDK app_env。

SDK 1.3.5 的 ``bocomagent.common.config`` 在模块级构造 ``Settings`` 单例；
未先经平台 ``micro_config`` 注册 ``app_env`` 时，记忆默认配置会触发必填项
校验失败。测试统一走与 ``runtime/main.py`` 相同的配置初始化，再导入被测模块。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_RUNTIME_DIR = _TESTS_DIR.parent / "runtime"
for _path in (_TESTS_DIR, _RUNTIME_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

if importlib.util.find_spec("bocomagent") is not None:
    import micro_config

    micro_config.init("sit")
