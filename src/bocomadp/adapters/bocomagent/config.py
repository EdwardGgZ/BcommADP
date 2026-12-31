"""Agent 配置块的 SDK 模型校验。

SDK 的 ``agent_config.config_json`` 只认识 memory / context / workspace /
knowledge / telemetry 五块，且各块是严格模型（``extra="forbid"``）。平台在写入前调用
框架自己的解析函数校验并归一化，保证 SDK 是配置结构与字段的唯一真源。

配置数据本身仍一律经 manage API 读写；本适配器只借用框架类型，不碰框架
进程内策略存储。
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

_CONFIG_BLOCKS = ("memory", "context", "workspace", "knowledge", "telemetry")


class BocomAgentConfigPolicy:
    """按 SDK 1.3.5 策略模型校验配置块。"""

    def validate(
        self, config: dict[str, Any], *, agent_code: str = ""
    ) -> dict[str, Any]:
        if not isinstance(config, dict):
            raise ValueError("config 必须是对象")
        unknown = [key for key in config if key not in _CONFIG_BLOCKS]
        if unknown:
            raise ValueError(
                f"agent {agent_code!r} 的配置块不受 SDK 支持: {', '.join(map(str, unknown))}"
            )

        result: dict[str, Any] = {}
        for block in _CONFIG_BLOCKS:
            if block not in config:
                continue
            raw = config[block]
            if raw is None:
                result[block] = None
                continue
            result[block] = self._parse_block(block, raw, agent_code)
        return result

    @staticmethod
    def _parse_block(block: str, raw: Any, agent_code: str) -> dict[str, Any]:
        from bocomagent.config_runtime.spec.knowledge_policy import (
            parse_knowledge_policy,
        )
        from bocomagent.config_runtime.spec.workspace_spec import (
            parse_workspace_spec,
        )
        from bocomagent.config_runtime.spec.agent_spec import (
            parse_context_policy,
            parse_memory_policy,
            parse_telemetry_policy,
        )

        try:
            if block == "workspace":
                from .workspace.workspace_k8s import install_k8s_workspace_support

                install_k8s_workspace_support()
                parsed = parse_workspace_spec(raw)
            else:
                parsers = {
                    "memory": parse_memory_policy,
                    "context": parse_context_policy,
                    "knowledge": parse_knowledge_policy,
                    "telemetry": parse_telemetry_policy,
                }
                parsed = parsers[block](raw, agent_code)
        except (ValidationError, RuntimeError, TypeError) as exc:
            raise ValueError(
                f"agent {agent_code!r} 的 {block} 配置非法: {exc}"
            ) from exc
        if parsed is None:
            raise ValueError(f"agent {agent_code!r} 的 {block} 配置不能为空")
        if hasattr(parsed, "model_dump"):
            return dict(parsed.model_dump())
        return {
            "enabled": parsed.enabled,
            "backend": parsed.backend,
            "isolation": parsed.isolation,
            "options": dict(parsed.options),
        }
