"""bocom-starter 环境配置装配（对齐 SDK 1.3.5 的 app_env 配置源）。

配置文件 ``micro_config/microapp_config_{ENV}.py``（当前有 sit / uat / local / prd）
各导出两个 **互不混用** 的 dict：

- ``microapp_config``：微应用注册 / 续约参数（dotted key），供宿主按需使用；
- ``app_env``：业务 / SDK 配置（扁平 key，即原 ``.env.*`` 的内容）。Stage 1 由
  ``init()`` 经 ``register_app_env()`` 注册进 SDK 的独立配置源
  （``bocomagent.common.config_source`` → ``AppEnvSource``），**不写 os.environ**；
  优先级：平台 env > app_env > 字段默认值。

时序铁律：``app_env`` 必须在任何 ``bocomagent.*config`` import **之前**注册——
SDK 在 ``common.config`` 模块级就构造 ``settings`` 单例，晚注册读不到。
1.3.1 的 ``bocomagent.app.config`` 兼容垫片与 ``BAGENT_ENV_FILE`` 依赖已移除。

环境按 ``ENV`` 直接匹配 ``microapp_config_{ENV}.py``（如 ``ENV=prd`` →
``microapp_config_prd.py``）；不设 = local（本地 mock）；不再提供 ``.env.*`` 文件。

对外出口（PEP 562 惰性，导入模块本身不触发配置加载）：

- ``MICROAPP_CONFIG``：仅微应用 dict，不触发 Settings 单例
- ``APP_CONFIG``：全量配置聚合根（settings + 环境信息 + 微应用/系统配置）
"""
import importlib
import os
import re
from pathlib import Path

_DEFAULT_ENV = "local"
_ENV_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _resolve_here() -> Path:
    root = os.environ.get("PYZ_ROOT_DIR")
    if root:
        candidate = Path(root) / "micro_config"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent


_HERE = _resolve_here()


def _resolve_env_name(env: str | None = None) -> tuple[str, str]:
    """返回 ``(raw, env_name)``：raw 为空 = 本地开发，env_name 用于匹配配置模块。"""
    raw = (env if env is not None else os.getenv("ENV", "")).strip().lower()
    env_name = raw or _DEFAULT_ENV
    if not _ENV_NAME_RE.match(env_name):
        raise ValueError(
            f"Invalid environment: {env_name!r}"
            "（ENV 需匹配 [a-z][a-z0-9_]*，对应 microapp_config_<env>.py）"
        )
    return raw, env_name


def _load_config_module(env_name: str):
    """加载对应环境配置模块；缺文件 fail-fast，不静默连到别的环境的库。"""
    module_name = f".microapp_config_{env_name}"
    try:
        return importlib.import_module(module_name, __package__)
    except ModuleNotFoundError as exc:
        raise FileNotFoundError(
            f"ENV={env_name} 但缺少环境配置模块: {module_name} "
            f"（应位于 {_HERE} 下）"
        ) from exc


def _load_microapp_config(env_name: str) -> dict[str, object]:
    """只取微应用 dict，绝不把 app_env 混进 micro_app_config。"""
    return dict(_load_config_module(env_name).microapp_config)


def init(env: str | None = None):
    """初始化全量配置：注册 app_env → 构造 Settings → 聚合 AppConfig。幂等。"""
    raw, env_name = _resolve_env_name(env)
    module = _load_config_module(env_name)
    config_file = _HERE / f"microapp_config_{env_name}.py"

    # 时序铁律：先注册，再 import SDK 配置层（后者模块级即构造 settings 单例）。
    # replace=True 按 ENV 全量快照整体替换，避免二次 init 换环境时旧 key 残留。
    from bocomagent.common.config_source import register_app_env

    register_app_env(dict(module.app_env), replace=True)

    from bocomagent.common.config import AppConfig, init_settings, set_app_config

    from .client import SYSTEM_INFO

    settings = init_settings()

    app_config = AppConfig(
        settings,
        # 生效环境：部署态取 ENV，本地开发（未注入）显式标为 local
        env_name=raw or "local",
        env_file=config_file,
        extras={
            "microapp_config": dict(module.microapp_config),
            "system_info": SYSTEM_INFO,
        },
    )
    set_app_config(app_config)
    print(f"[INFO] ENV={raw or '未设置(本地)'}，已加载环境配置: {config_file}")
    return app_config


def load_microapp_config(env: str | None = None) -> dict[str, object]:
    """仅加载微应用配置 dict，不触发 Settings 构造。"""
    _, env_name = _resolve_env_name(env)
    return _load_microapp_config(env_name)


def __getattr__(name: str):
    if name == "MICROAPP_CONFIG":
        value = load_microapp_config()
        globals()[name] = value
        return value
    if name == "APP_CONFIG":
        value = init()
        globals()[name] = value
        return value
    raise AttributeError(f"micro_config 无属性: {name}")
