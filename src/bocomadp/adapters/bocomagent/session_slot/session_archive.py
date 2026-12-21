"""会话归档存储端口与实现（研究原型，不改生产代码与 SDK whl）。

无状态沙箱复用要求会话数据不留在容器里：会话激活前从对象存储恢复
（stage-in），归还时推回并清空（stage-out）。本模块只负责"会话键 →
文件树"的存取，槽位粘滞与归还流程在 :mod:`.slot_pool`。

设计要点：

- :class:`SessionArchiveStore` 是唯一端口，调用方不绑定具体对象存储。
- :class:`LocalDirArchiveStore` 用本地目录模拟对象存储，供研发/测试与
  原型验证使用，零外部依赖。
- :class:`S3ArchiveStore` 走 S3 兼容协议（MinIO / 行内 OSS 的 S3 端点），
  boto3 为可选依赖、构造时才加载；未安装时给出明确错误，不影响原型。
- 对象键由 :func:`archive_key` 统一构造，路径片段做白名单校验，杜绝
  路径穿越——用户/会话标识不可信，直接进入文件路径前必须校验。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Protocol, Sequence, runtime_checkable

#: 路径片段白名单：字母数字与少量安全符号，禁止 / \ 与 .. 穿越。
_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def safe_segment(value: str) -> str:
    """校验单个路径片段；非法值抛 ValueError。"""
    segment = str(value or "").strip()
    if not _SAFE_SEGMENT.match(segment) or ".." in segment:
        raise ValueError(f"非法存储路径片段：{value!r}")
    return segment


def archive_key(
    *, tenant: str, agent: str, user: str, session: str
) -> str:
    """构造会话归档键 ``tenant/agent/user/session``。"""
    return "/".join(
        safe_segment(item)
        for item in (tenant, agent, user, session)
    )


@runtime_checkable
class SessionArchiveStore(Protocol):
    """会话归档存储端口：按会话键存取整棵文件树。"""

    async def put(self, key: str, rel_path: str, data: bytes) -> None:
        """写入会话键下的一块内容（对象或文件）。"""
        ...

    async def get(self, key: str, rel_path: str) -> bytes | None:
        """读取会话键下的一块内容；不存在返回 None。"""
        ...

    async def list(self, key: str) -> list[str]:
        """列出会话键下的相对路径（不含目录项）。"""
        ...

    async def delete(self, key: str, rel_path: str) -> None:
        """删除会话键下的一块内容；不存在不报错。"""
        ...

    async def delete_prefix(self, key: str) -> None:
        """删除整个会话键下的所有内容（会话归档清空）。"""
        ...


def _split_key(key: str) -> tuple[str, ...]:
    """校验会话键，返回分段元组（每段单独校验，杜绝穿越）。"""
    parts = tuple(str(key or "").strip().split("/"))
    if not parts or any(not safe_segment(p) for p in parts):
        raise ValueError(f"非法会话键：{key!r}")
    return parts


def _split_rel(rel_path: str) -> tuple[str, ...]:
    """校验相对路径，返回分段元组。"""
    parts = tuple(str(rel_path or "").strip().split("/"))
    if not parts or any(not safe_segment(p) for p in parts):
        raise ValueError(f"非法相对路径：{rel_path!r}")
    return parts


class LocalDirArchiveStore:
    """本地目录模拟对象存储：研发/测试与原型验证使用，零外部依赖。

    会话键与相对路径都落在 ``root`` 下，写前做白名单校验防路径穿越。
    与真实对象存储的差异仅在介质，语义（put/get/list/delete）一致。
    """

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self._root = Path(root).resolve()

    def _key_dir(self, key: str) -> Path:
        return self._root.joinpath(*_split_key(key))

    async def put(self, key: str, rel_path: str, data: bytes) -> None:
        target = self._key_dir(key).joinpath(*_split_rel(rel_path))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    async def get(self, key: str, rel_path: str) -> bytes | None:
        target = self._key_dir(key).joinpath(*_split_rel(rel_path))
        if not target.is_file():
            return None
        return target.read_bytes()

    async def list(self, key: str) -> list[str]:
        base = self._key_dir(key)
        if not base.is_dir():
            return []
        return sorted(
            item.relative_to(base).as_posix()
            for item in base.rglob("*")
            if item.is_file()
        )

    async def delete(self, key: str, rel_path: str) -> None:
        target = self._key_dir(key).joinpath(*_split_rel(rel_path))
        if target.is_file():
            target.unlink()

    async def delete_prefix(self, key: str) -> None:
        import shutil

        base = self._key_dir(key)
        if base.is_dir():
            shutil.rmtree(base)


class S3ArchiveStore:
    """S3 兼容对象存储（MinIO / 行内 OSS 的 S3 端点）。

    boto3 为可选依赖、构造时才加载；未安装时给出明确错误，不影响
    LocalDirArchiveStore 的原型验证。凭据与端点由调用方注入，不在此
    模块读取环境，便于多套部署共用。
    """

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str = "us-east-1",
    ) -> None:
        try:
            import boto3  # type: ignore[import-not-found]
        except ImportError as exc:  # pragma: no cover - 可选依赖
            raise RuntimeError(
                "S3ArchiveStore 需要 boto3（可选依赖）；原型验证可用 "
                "LocalDirArchiveStore"
            ) from exc
        self._bucket = bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url or None,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
        )

    async def put(self, key: str, rel_path: str, data: bytes) -> None:
        self._client.put_object(
            Bucket=self._bucket, Key=f"{key}/{rel_path}", Body=data
        )

    async def get(self, key: str, rel_path: str) -> bytes | None:
        from botocore.exceptions import ClientError  # type: ignore

        try:
            obj = self._client.get_object(
                Bucket=self._bucket, Key=f"{key}/{rel_path}"
            )
        except ClientError as exc:  # pragma: no cover - 依赖真实 S3
            if exc.response.get("Error", {}).get("Code") in (
                "NoSuchKey", "404", "NotFound"
            ):
                return None
            raise
        return obj["Body"].read()

    async def list(self, key: str) -> list[str]:
        prefix = f"{key}/"
        response = self._client.list_objects_v2(
            Bucket=self._bucket, Prefix=prefix
        )
        return sorted(
            item["Key"][len(prefix):]
            for item in response.get("Contents", [])
            if item["Key"] != prefix
        )

    async def delete(self, key: str, rel_path: str) -> None:
        self._client.delete_object(
            Bucket=self._bucket, Key=f"{key}/{rel_path}"
        )

    async def delete_prefix(self, key: str) -> None:
        prefix = f"{key}/"
        response = self._client.list_objects_v2(
            Bucket=self._bucket, Prefix=prefix
        )
        objects = [
            {"Key": item["Key"]}
            for item in response.get("Contents", [])
        ]
        if objects:
            self._client.delete_objects(
                Bucket=self._bucket, Delete={"Objects": objects}
            )


__all__ = [
    "SessionArchiveStore",
    "LocalDirArchiveStore",
    "S3ArchiveStore",
    "archive_key",
    "safe_segment",
]
