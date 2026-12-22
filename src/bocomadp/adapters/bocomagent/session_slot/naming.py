"""槽位物理归属键的可读命名。

槽位模式下 ``physical_owner`` 形如 ``session-slot:{i}``，槽位号本身就是
稳定、唯一的物理标识，无需再做哈希：哈希既不可读，也丢失了槽位序号。
本模块把槽位键映射为可读的池名片段（``slot-{i}``），非槽位键（业务池/
调试池的 ``user::owner``）仍由调用方哈希，保持原隔离语义不变。
"""

from __future__ import annotations

import re

SLOT_OWNER_PREFIX = "session-slot:"
_SLOT_OWNER_RE = re.compile(r"^session-slot:(\d+)$")


def slot_index_of(physical_owner: str) -> int | None:
    """解析槽位归属键；非槽位键返回 None。"""
    match = _SLOT_OWNER_RE.match(str(physical_owner))
    return int(match.group(1)) if match else None


def pool_name_of(physical_owner: str, *, hashed: str) -> str:
    """池名片段：槽位键用可读 ``slot-{i}``，其余保持原哈希。"""
    index = slot_index_of(physical_owner)
    return f"slot-{index}" if index is not None else hashed
