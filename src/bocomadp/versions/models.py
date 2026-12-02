"""版本号规则与版本域异常。"""

from __future__ import annotations

import re
from datetime import datetime

VERSION_PATTERN = re.compile(r"^v(\d{8})\.(\d+)$")


class VersionError(ValueError):
    """版本号或快照异常。"""


def next_version(existing: list[str], *, now: datetime | None = None) -> str:
    """根据已有版本号生成下一个版本号。

    格式 vYYYYMMDD.N；同日取最大 N + 1，跨日从 1 起。
    """
    current = (now or datetime.now()).strftime("%Y%m%d")
    prefix = f"v{current}."
    max_seq = 0
    for item in existing:
        if not isinstance(item, str) or not item.startswith(prefix):
            continue
        match = VERSION_PATTERN.fullmatch(item)
        if match and match.group(1) == current:
            max_seq = max(max_seq, int(match.group(2)))
    return f"{prefix}{max_seq + 1}"
