"""会话归档存储端口与实现（研究原型，不改生产代码与 SDK whl）。

无状态沙箱复用要求会话数据不留在容器里：会话激活前从对象存储恢复
（stage-in），归还时推回并清空（stage-out）。本模块只负责"会话键 →
文件树"的存取，槽位粘滞与归还流程在 :mod:`.slot_pool`。

设计要点：

- :class:`SessionArchiveStore` 是唯一端口，调用方不绑定具体对象存储。
- :class:`SessionArchiveWriter` 提供版本化写入：stage-out 先写入独立版本，
  全部文件成功后原子切换当前版本指针；中途失败丢弃未提交版本，旧版本
  保持完整可见，避免半新半旧归档污染。
- :class:`LocalDirArchiveStore` 用本地目录模拟对象存储，供研发/测试与
  原型验证使用，零外部依赖。
- :class:`S3ArchiveStore` 走 S3 兼容协议（MinIO / 行内 OSS 的 S3 端点），
  boto3 为可选依赖、构造时才加载；未安装时给出明确错误，不影响原型。
- 对象键由 :func:`archive_key` 统一构造，路径片段做白名单校验，杜绝
  路径穿越——用户/会话标识不可信，直接进入文件路径前必须校验。
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Protocol, runtime_checkable

logger = logging.getLogger("bocomadp.adapters.session_archive")

#: 路径片段白名单：字母数字/下划线开头与少量安全符号，禁止 / \ 与 .. 穿越。
#: 下划线开头用于平台内部智能体码（如 ``_agent-creator``；以点开头仍禁止，
#: 避免与归档内部隐藏目录冲突）。
_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")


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


def _new_version_id() -> str:
    return uuid.uuid4().hex


@runtime_checkable
class SessionArchiveWriter(Protocol):
    """一次版本化归档写入事务：put 全部成功后 commit，失败则 abort。"""

    async def put(self, rel_path: str, data: bytes) -> None:
        """向未提交版本写入一块内容。"""
        ...

    async def commit(self) -> None:
        """原子发布当前版本为最新提交版本。"""
        ...

    async def abort(self) -> None:
        """丢弃未提交版本；已提交版本保持原样。"""
        ...


@runtime_checkable
class SessionArchiveStore(Protocol):
    """会话归档存储端口：按会话键存取整棵文件树。"""

    async def begin_write(self, key: str) -> SessionArchiveWriter:
        """开始一次会话归档的版本化写入事务。"""
        ...

    async def put(self, key: str, rel_path: str, data: bytes) -> None:
        """直接写入当前版本的一块内容（单文件便捷入口）。"""
        ...

    async def get(self, key: str, rel_path: str) -> bytes | None:
        """读取当前提交版本的一块内容；不存在返回 None。"""
        ...

    async def list(self, key: str) -> list[str]:
        """列出当前提交版本下的相对路径（不含目录项）。"""
        ...

    async def delete(self, key: str, rel_path: str) -> None:
        """删除当前版本下的一块内容；不存在不报错。"""
        ...

    async def delete_prefix(self, key: str) -> None:
        """删除整个会话键下的所有版本与内容。"""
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


class _LocalArchiveWriter:
    """本地目录版本化写入器：先写隐藏版本目录，commit 时切换指针。"""

    def __init__(
        self, store: "LocalDirArchiveStore", key: str, version_id: str
    ) -> None:
        self._store = store
        self._key = key
        self._version_id = version_id
        self._dir = store._version_dir(key, version_id)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._done = False

    def _ensure_open(self) -> None:
        if self._done:
            raise RuntimeError("归档写入事务已结束")

    async def put(self, rel_path: str, data: bytes) -> None:
        self._ensure_open()
        target = self._dir.joinpath(*_split_rel(rel_path))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    async def commit(self) -> None:
        self._ensure_open()
        previous = self._store._current_version(self._key)
        self._store._publish_version(self._key, self._version_id)
        # 指针切换成功即视为已提交，后续清理失败不得被 abort 反向删除。
        self._done = True
        if previous and previous != self._version_id:
            try:
                self._store._delete_version(self._key, previous)
            except Exception:  # noqa: BLE001 - 旧版本清理失败不阻断提交
                logger.warning(
                    "归档旧版本清理失败 (key=%r, version=%r)",
                    self._key,
                    previous,
                    exc_info=True,
                )

    async def abort(self) -> None:
        if self._done:
            return
        self._done = True
        shutil.rmtree(self._dir, ignore_errors=True)


class LocalDirArchiveStore:
    """本地目录模拟对象存储：研发/测试与原型验证使用，零外部依赖。

    会话键与相对路径都落在 ``root`` 下，写前做白名单校验防路径穿越。
    内部布局 ``<key>/.versions/<version>/<rel>`` + ``<key>/.current`` 指针；
    隐藏段首字符为点，不满足相对路径白名单，不会与用户文件冲突。
    与真实对象存储的差异仅在介质，语义（版本提交/get/list/delete）一致。
    """

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self._root = Path(root).resolve()

    def _base(self, key: str) -> Path:
        return self._root.joinpath(*_split_key(key))

    def _version_dir(self, key: str, version_id: str) -> Path:
        return self._base(key) / ".versions" / version_id

    def _current_file(self, key: str) -> Path:
        return self._base(key) / ".current"

    def _current_version(self, key: str) -> str | None:
        try:
            raw = self._current_file(key).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        version = raw.strip()
        return version or None

    def _publish_version(self, key: str, version_id: str) -> None:
        base = self._base(key)
        base.mkdir(parents=True, exist_ok=True)
        tmp = base / f".current.{_new_version_id()}.tmp"
        tmp.write_text(version_id, encoding="utf-8")
        os.replace(tmp, self._current_file(key))

    def _delete_version(self, key: str, version_id: str) -> None:
        target = self._version_dir(key, version_id)
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)

    async def begin_write(self, key: str) -> SessionArchiveWriter:
        _split_key(key)
        return _LocalArchiveWriter(self, key, _new_version_id())

    async def put(self, key: str, rel_path: str, data: bytes) -> None:
        _split_key(key)
        rel_parts = _split_rel(rel_path)
        version = self._current_version(key)
        if version is None:
            version = _new_version_id()
            target = self._version_dir(key, version).joinpath(*rel_parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            self._publish_version(key, version)
            return
        target = self._version_dir(key, version).joinpath(*rel_parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    async def get(self, key: str, rel_path: str) -> bytes | None:
        rel_parts = _split_rel(rel_path)
        version = self._current_version(key)
        if version is None:
            return None
        target = self._version_dir(key, version).joinpath(*rel_parts)
        if not target.is_file():
            return None
        return target.read_bytes()

    async def list(self, key: str) -> list[str]:
        version = self._current_version(key)
        if version is None:
            return []
        base = self._version_dir(key, version)
        if not base.is_dir():
            return []
        return sorted(
            item.relative_to(base).as_posix()
            for item in base.rglob("*")
            if item.is_file()
        )

    async def delete(self, key: str, rel_path: str) -> None:
        rel_parts = _split_rel(rel_path)
        version = self._current_version(key)
        if version is None:
            return
        target = self._version_dir(key, version).joinpath(*rel_parts)
        if target.is_file():
            target.unlink()

    async def delete_prefix(self, key: str) -> None:
        base = self._base(key)
        if base.is_dir():
            shutil.rmtree(base)


class _S3ArchiveWriter:
    """S3 版本化写入器：对象先写隐藏版本前缀，commit 切换 .current 对象。"""

    def __init__(
        self, store: "S3ArchiveStore", key: str, version_id: str
    ) -> None:
        self._store = store
        self._key = key
        self._version_id = version_id
        self._done = False

    def _ensure_open(self) -> None:
        if self._done:
            raise RuntimeError("归档写入事务已结束")

    async def put(self, rel_path: str, data: bytes) -> None:
        self._ensure_open()
        _split_rel(rel_path)
        self._store._put_version_object(
            self._key, self._version_id, rel_path, data
        )

    async def commit(self) -> None:
        self._ensure_open()
        previous = self._store._current_version(self._key)
        self._store._publish_version(self._key, self._version_id)
        # 指针切换成功即视为已提交，后续清理失败不得被 abort 反向删除。
        self._done = True
        if previous and previous != self._version_id:
            try:
                self._store._delete_version(self._key, previous)
            except Exception:  # noqa: BLE001 - 旧版本清理失败不阻断提交
                logger.warning(
                    "归档旧版本清理失败 (key=%r, version=%r)",
                    self._key,
                    previous,
                    exc_info=True,
                )

    async def abort(self) -> None:
        if self._done:
            return
        self._done = True
        self._store._delete_objects_with_prefix(
            f"{self._key}/.versions/{self._version_id}/"
        )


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

    @staticmethod
    def _is_missing(exc: Exception) -> bool:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code")
        return code in ("NoSuchKey", "404", "NotFound")

    def _current_version(self, key: str) -> str | None:
        from botocore.exceptions import ClientError  # type: ignore

        try:
            obj = self._client.get_object(
                Bucket=self._bucket, Key=f"{key}/.current"
            )
        except ClientError as exc:
            if self._is_missing(exc):
                return None
            raise
        raw = obj["Body"].read()
        version = (
            raw.decode("utf-8").strip()
            if isinstance(raw, bytes)
            else str(raw).strip()
        )
        return version or None

    def _publish_version(self, key: str, version_id: str) -> None:
        self._client.put_object(
            Bucket=self._bucket,
            Key=f"{key}/.current",
            Body=version_id.encode("utf-8"),
        )

    def _put_version_object(
        self, key: str, version_id: str, rel_path: str, data: bytes
    ) -> None:
        self._client.put_object(
            Bucket=self._bucket,
            Key=f"{key}/.versions/{version_id}/{rel_path}",
            Body=data,
        )

    def _list_keys(self, prefix: str) -> list[str]:
        keys: list[str] = []
        token: str | None = None
        while True:
            kwargs: dict[str, object] = {
                "Bucket": self._bucket,
                "Prefix": prefix,
            }
            if token:
                kwargs["ContinuationToken"] = token
            response = self._client.list_objects_v2(**kwargs)
            keys.extend(
                item["Key"] for item in response.get("Contents", [])
            )
            if not response.get("IsTruncated"):
                break
            token = response.get("NextContinuationToken")
        return keys

    def _delete_keys(self, keys: list[str]) -> None:
        for start in range(0, len(keys), 1000):
            batch = keys[start:start + 1000]
            self._client.delete_objects(
                Bucket=self._bucket,
                Delete={"Objects": [{"Key": k} for k in batch]},
            )

    def _delete_objects_with_prefix(self, prefix: str) -> None:
        keys = self._list_keys(prefix)
        if keys:
            self._delete_keys(keys)

    def _delete_version(self, key: str, version_id: str) -> None:
        self._delete_objects_with_prefix(
            f"{key}/.versions/{version_id}/"
        )

    async def begin_write(self, key: str) -> SessionArchiveWriter:
        _split_key(key)
        return _S3ArchiveWriter(self, key, _new_version_id())

    async def put(self, key: str, rel_path: str, data: bytes) -> None:
        _split_key(key)
        _split_rel(rel_path)
        version = self._current_version(key)
        if version is None:
            version = _new_version_id()
            self._put_version_object(key, version, rel_path, data)
            self._publish_version(key, version)
            return
        self._put_version_object(key, version, rel_path, data)

    async def get(self, key: str, rel_path: str) -> bytes | None:
        _split_key(key)
        _split_rel(rel_path)
        version = self._current_version(key)
        if version is None:
            return None
        from botocore.exceptions import ClientError  # type: ignore

        try:
            obj = self._client.get_object(
                Bucket=self._bucket,
                Key=f"{key}/.versions/{version}/{rel_path}",
            )
        except ClientError as exc:  # pragma: no cover - 依赖真实 S3
            if self._is_missing(exc):
                return None
            raise
        return obj["Body"].read()

    async def list(self, key: str) -> list[str]:
        _split_key(key)
        version = self._current_version(key)
        if version is None:
            return []
        prefix = f"{key}/.versions/{version}/"
        return sorted(
            obj_key[len(prefix):]
            for obj_key in self._list_keys(prefix)
            if obj_key.startswith(prefix) and obj_key != prefix
        )

    async def delete(self, key: str, rel_path: str) -> None:
        _split_key(key)
        _split_rel(rel_path)
        version = self._current_version(key)
        if version is None:
            return
        self._client.delete_object(
            Bucket=self._bucket,
            Key=f"{key}/.versions/{version}/{rel_path}",
        )

    async def delete_prefix(self, key: str) -> None:
        _split_key(key)
        self._delete_objects_with_prefix(f"{key}/")


__all__ = [
    "SessionArchiveStore",
    "SessionArchiveWriter",
    "LocalDirArchiveStore",
    "S3ArchiveStore",
    "archive_key",
    "safe_segment",
]
