"""产品能力后端开关：SDK 原生实现 vs 平台实现。

默认走 SDK 已有能力；SDK 缺失的能力（知识库/RAG、定时任务、TTS、
MCP Hub 目录、凭证 CRUD）才走平台实现，借鉴原平台改造。

环境变量：BOCOMADP_CAPABILITY_<大写能力名>，例如
``BOCOMADP_CAPABILITY_SKILL=platform``。运行时可通过 API 手动切换。
"""

from __future__ import annotations

import os
import threading
from typing import Any

from fastapi import HTTPException

from .products.identity import platform_router

# 能力 -> (默认后端, 允许的后端)。SDK 缺失的能力只允许 platform。
_CAPABILITIES: dict[str, tuple[str, tuple[str, ...]]] = {
    "skill": ("sdk", ("sdk", "platform")),
    "mcp": ("sdk", ("sdk", "platform")),
    "workspace": ("sdk", ("sdk", "platform")),
    "skill_hub": ("sdk", ("sdk", "platform")),
    "mcp_hub": ("platform", ("platform",)),
    "knowledge": ("platform", ("platform",)),
    "schedule": ("platform", ("platform",)),
    "credential": ("platform", ("platform",)),
    "tts": ("platform", ("platform",)),
}

_lock = threading.Lock()
_current: dict[str, str] = {}


def _initial(name: str, default: str) -> str:
    value = os.getenv(f"BOCOMADP_CAPABILITY_{name.upper()}", default).strip().lower()
    return value if value in _CAPABILITIES[name][1] else default


with _lock:
    for _name, (_default, _) in _CAPABILITIES.items():
        _current[_name] = _initial(_name, _default)


def list_capabilities() -> list[dict[str, Any]]:
    with _lock:
        return [
            {
                "name": name,
                "backend": _current[name],
                "default": default,
                "available": list(allowed),
                "sdk_native": "sdk" in allowed,
            }
            for name, (default, allowed) in _CAPABILITIES.items()
        ]


def get_backend(name: str) -> str:
    with _lock:
        if name not in _current:
            raise KeyError(f"unknown capability: {name}")
        return _current[name]


def set_backend(name: str, backend: str) -> str:
    backend = backend.strip().lower()
    with _lock:
        if name not in _CAPABILITIES:
            raise KeyError(f"unknown capability: {name}")
        if backend not in _CAPABILITIES[name][1]:
            raise ValueError(
                f"capability {name} only supports {_CAPABILITIES[name][1]}"
            )
        _current[name] = backend
        return backend


router = platform_router(
    prefix="/api/platform/capabilities", tags=["platform-capabilities"]
)


@router.get("")
async def get_capabilities() -> dict[str, Any]:
    return {"capabilities": list_capabilities()}


@router.patch("/{name}")
async def switch_capability(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    backend = str(payload.get("backend") or "")
    try:
        applied = set_backend(name, backend)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"name": name, "backend": applied}
