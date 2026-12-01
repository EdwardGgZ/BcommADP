# -*- coding: utf-8 -*-
"""请假申请 Mock 脚本（技能 leave-management 的测试用脚本）。

由框架的 ``run_skill_script_leave_management`` 工具以子进程方式执行：

    python submit_leave_request.py --start-time 2026-11-05 --end-time 2026-11-07 \
        --leave-type annual --reason "个人事务"

约定（对齐技能脚本规范）：

- 结果以 UTF-8 JSON 打印到 **stdout**（LLM 只能看到 stdout，写文件无效）；
- 参数格式错误 / 逻辑矛盾 → stderr + 退出码 2，让模型据此纠正重试；
- 业务性拒绝（余额不足等）仍走 stdout JSON，``success=false`` + ``status=rejected``；
- 申请人取会话参数 ``FINX_USER_ID``（由执行器注入），读不到则记为 ``unknown``。
"""
import argparse
import json
import os
import random
import sys
from datetime import date, datetime

# 假期余额 Mock 数据（单位：天）；年假 10 天与 SKILL.md 的示例（扣 3 天剩 7 天）保持一致
BALANCE = {"annual": 10, "sick": 10, "personal": 5}
LEAVE_TYPE_TEXT = {"annual": "年假", "sick": "病假", "personal": "事假", "other": "其他"}
DATE_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%d")
# 单次超过该天数转人工审批，用于演示 pending 分支
MAX_SINGLE_DAYS = 7


def parse_time(raw: str, field: str) -> datetime:
    """解析 ``YYYY-MM-DD`` 或 ``YYYY-MM-DD HH:MM``，失败抛 ValueError。"""
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(raw.strip(), fmt)
        except ValueError:
            continue
    raise ValueError(f"{field} 格式应为 YYYY-MM-DD 或 YYYY-MM-DD HH:MM，收到：{raw!r}")


def build_result(args: argparse.Namespace, start: datetime, end: datetime) -> dict:
    """按 Mock 规则生成审批结果（不落盘、不联网）。"""
    leave_type = args.leave_type
    # 自然日口径，含首尾：2026-11-05 至 2026-11-07 = 3 天
    days = (end.date() - start.date()).days + 1
    # 匿名占位（"anonymous"）是网关未带 token 时的降级值（如接口探针），
    # 不是真实申请人；按会话参数约定由消费方过滤，避免单据上出现假身份。
    applicant = os.environ.get("FINX_USER_ID") or ""
    if applicant == "anonymous":
        applicant = ""
    applicant = applicant or "unknown"
    reason = (args.reason or "").strip()

    balance = dict(BALANCE)
    remaining = balance.get(leave_type, 0)

    if days > remaining:
        status, status_text = "rejected", "审批拒绝"
        message = (
            f"{LEAVE_TYPE_TEXT[leave_type]}余额不足：本次申请 {days} 天，"
            f"剩余 {remaining} 天。"
        )
        balance[leave_type] = remaining
        approver = "直属主管"
    elif days > MAX_SINGLE_DAYS:
        status, status_text = "pending", "审批中"
        message = f"单次请假超过 {MAX_SINGLE_DAYS} 天，已转部门负责人人工审批。"
        balance[leave_type] = remaining - days
        approver = "部门负责人"
    else:
        status, status_text = "approved", "审批通过"
        message = (
            f"您的 {days} 天{LEAVE_TYPE_TEXT[leave_type]}申请已审批通过，"
            f"请安排好工作交接。"
        )
        balance[leave_type] = remaining - days
        approver = "直属主管"

    return {
        "success": status != "rejected",
        "application_id": f"LEAVE-{date.today():%Y%m%d}-{random.randint(1, 9999):04d}",
        "applicant": applicant,
        "status": status,
        "status_text": status_text,
        "start_time": start.strftime("%Y-%m-%d"),
        "end_time": end.strftime("%Y-%m-%d"),
        "duration_days": days,
        "leave_type": leave_type,
        "reason": reason,
        "remaining_balance": balance,
        "approver": approver,
        "message": message,
    }


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description="提交请假申请（Mock，不访问真实审批系统）")
    parser.add_argument("--start-time", required=True, help="请假开始时间 YYYY-MM-DD [HH:MM]")
    parser.add_argument("--end-time", required=True, help="请假结束时间 YYYY-MM-DD [HH:MM]")
    parser.add_argument(
        "--leave-type",
        default="annual",
        choices=sorted(LEAVE_TYPE_TEXT),
        help="请假类型，默认 annual",
    )
    parser.add_argument("--reason", default="", help="请假原因，默认空")
    args = parser.parse_args(argv)

    try:
        start = parse_time(args.start_time, "--start-time")
        end = parse_time(args.end_time, "--end-time")
    except ValueError as e:
        print(f"[error] {e}", file=sys.stderr)
        return 2

    if end < start:
        print("[error] 结束时间不能早于开始时间", file=sys.stderr)
        return 2

    print(json.dumps(build_result(args, start, end), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
