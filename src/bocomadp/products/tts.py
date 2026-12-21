"""平台侧 TTS 模型候选列表（SDK 无 TTS 能力，借鉴原平台 _tts_model.py）。

仅提供模型目录查询；实际语音合成由凭证提供方的外部服务承担，
不在本平台实现音频生成链路。
"""

from __future__ import annotations

from typing import Any

from .identity import platform_router

router = platform_router(prefix="/api/tts-model", tags=["platform-tts"])

TTS_MODELS: dict[str, list[dict[str, Any]]] = {
    "dashscope_credential": [
        {"name": "qwen3-tts-flash", "displayName": "Qwen3 TTS Flash", "provider": "dashscope"},
        {"name": "qwen3-tts-flash-realtime", "displayName": "Qwen3 TTS Flash 实时", "provider": "dashscope"},
    ],
    "openai_credential": [
        {"name": "tts-1", "displayName": "TTS-1", "provider": "openai"},
        {"name": "tts-1-hd", "displayName": "TTS-1 HD", "provider": "openai"},
        {"name": "gpt-4o-mini-tts", "displayName": "GPT-4o Mini TTS", "provider": "openai"},
    ],
    "gemini_credential": [
        {"name": "gemini-2.5-pro-preview-tts", "displayName": "Gemini 2.5 Pro TTS", "provider": "gemini"},
        {"name": "gemini-2.5-flash-preview-tts", "displayName": "Gemini 2.5 Flash TTS", "provider": "gemini"},
    ],
}


@router.get("/")
async def list_tts_models(provider: str = "dashscope_credential") -> dict[str, Any]:
    models = TTS_MODELS.get(provider) or []
    return {"models": models, "total": len(models)}
