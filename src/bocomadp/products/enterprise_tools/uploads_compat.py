"""原平台 uploads 下载接口兼容层：当前平台暂未接入会话文件下载。"""
from __future__ import annotations

from typing import Any


def get_upload_dependencies() -> tuple[Any, Any]:
    return None, None


async def download_urls_to_session(*args: Any, **kwargs: Any) -> list[Any]:
    raise RuntimeError("当前平台暂未接入会话 uploads 下载能力")
