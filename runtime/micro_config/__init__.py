"""bocom-starter 环境配置装配。

唯一职责 = 按 ``ENV`` 选择环境配置文件，加载交给 bocomagent.app.config：

- ``ENV=prd`` → ``.env.prd``
- ``ENV=sit``（默认）→ ``.env.sit``

不再提供 local 配置文件；环境差异由 ``ENV`` 与部署参数注入。

解析、类型校验、注入 os.environ 全部在 SDK 配置层
（``bocomagent.app.config.init_settings``），本模块不再直接读文件。

对外出口：

- ``APP_CONFIG``：全量配置聚合根（settings + 环境信息 + 微应用/系统配置）
- ``MICROAPP_CONFIG``：向后兼容旧引用
"""
import importlib
import os
from pathlib import Path

_DEFAULT_ENV = "sit"


def _resolve_here() -> Path:
    root = os.environ.get("PYZ_ROOT_DIR")
    if root:
        candidate = Path(root) / "micro_config"
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent


_HERE = _resolve_here()

_MICROAPP_MODULES = {
    "sit": ".microapp_config_sit",
    "uat": ".microapp_config_uat",
    "prd": ".microapp_config_prd",
}


def _resolve_env_name(env: str | None = None) -> tuple[str, str]:
    """返回 ``(raw, env_name)``：raw 为空 = 本地开发，env_name 用于选微应用配置。"""
    raw = (env if env is not None else os.getenv("ENV", "")).strip().lower()
    env_name = raw or _DEFAULT_ENV
    if env_name not in _MICROAPP_MODULES or env_name not in _ENV_FILES:
        raise ValueError(f"Unknown environment: {env_name}（仅支持 sit/prd）")
    return raw, env_name


_ENV_FILES: dict[str, str] = {
    "sit": ".env.sit",
    "prd": ".env.prd",
}


def _env_file_for(raw: str, env_name: str) -> Path:
    """按 ENV 选择 ``.env.sit`` / ``.env.prd``（不再支持 local 配置）。"""
    if env_name not in _ENV_FILES:
        raise ValueError(f"ENV 仅支持 sit/prd，当前为: {raw or env_name}")
    env_file = _HERE / _ENV_FILES[env_name]
    if not env_file.is_file():
        # fail-fast：宁可启动失败，不能静默连到别的环境的库
        raise FileNotFoundError(f"ENV={env_name} 但缺少环境配置文件: {env_file}")
    return env_file


def _load_microapp_config(env_name: str) -> dict[str, object]:
    module = importlib.import_module(_MICROAPP_MODULES[env_name], __package__)
    return dict(module.microapp_config)


def init(env: str | None = None):
    """初始化全量配置：只定位文件，加载交给 bocomagent.app.config。幂等。"""
    raw, env_name = _resolve_env_name(env)
    env_file = _env_file_for(raw, env_name)

    # 让 SDK 配置层按同一路径解析：导入 config.py 时即生效，不依赖调用顺序
    os.environ["BAGENT_ENV_FILE"] = str(env_file)

    from bocomagent.app.config import AppConfig, init_settings, set_app_config

    from .client import SYSTEM_INFO

    # Settings 单例在这里完成「load_dotenv(override=False) + 字段校验」
    settings = init_settings(env_file)

    app_config = AppConfig(
        settings,
        # 生效环境：部署态取 ENV，本地开发（未注入）显式标为 local
        env_name=raw or "local",
        env_file=env_file,
        extras={
            "microapp_config": _load_microapp_config(env_name),
            "system_info": SYSTEM_INFO,
        },
    )
    set_app_config(app_config)
    print(f"[INFO] ENV={raw or '未设置(本地)'}，已加载环境配置: {env_file}")
    return app_config


# 导入即初始化：main.py 的 `import micro_config` 行为保持不变
APP_CONFIG = init()
MICROAPP_CONFIG = APP_CONFIG.extras["microapp_config"]  # 向后兼容
