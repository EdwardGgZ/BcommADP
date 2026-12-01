"""把配置挂载计划写入 SDK 源码目录。"""

from __future__ import annotations

from pathlib import Path

from .models import ConfigMountPlan
from .renderers import (
    render_agents,
    render_env_overrides,
    render_middlewares,
    render_remote_expose,
    render_skills,
)


def _atomic_write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    temp_path.write_text(content, encoding="utf-8")
    temp_path.replace(path)
    return path


def install_config(plan: ConfigMountPlan, sdk_src_dir: Path) -> list[Path]:
    """将配置写入 SDK 的 `src/agent_configs` / `src/micro_config`。"""
    sdk_src_dir = Path(sdk_src_dir)
    config_dir = sdk_src_dir / "agent_configs"

    written = [
        _atomic_write(config_dir / "agents.yml", render_agents(plan)),
        _atomic_write(config_dir / "skills.yml", render_skills(plan)),
        _atomic_write(
            config_dir / "middlewares.yml", render_middlewares(plan)
        ),
        _atomic_write(
            config_dir / "remote_expose.yml", render_remote_expose(plan)
        ),
    ]

    if plan.env_overrides:
        written.append(
            _atomic_write(
                sdk_src_dir / "micro_config" / ".env.bocomadp",
                render_env_overrides(plan),
            )
        )

    return written
