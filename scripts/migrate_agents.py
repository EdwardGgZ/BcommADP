#!/usr/bin/env python3
"""存量 Agent 数据迁移 CLI。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bocomadp.migration import migrate_agents  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="迁移旧 Agent 导出到 SDK")
    parser.add_argument("--input", required=True, help="旧 Agent JSON 导出")
    parser.add_argument(
        "--sdk-src",
        required=True,
        help="SDK bocom-starter/src 目录",
    )
    parser.add_argument(
        "--payloads-out",
        help="manage 创建载荷输出路径（可选）",
    )
    args = parser.parse_args()

    result = migrate_agents(
        Path(args.input),
        Path(args.sdk_src),
        Path(args.payloads_out) if args.payloads_out else None,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
