---
name: leave-management
description: |
  智能请假管理技能，用于处理员工的请假申请场景。
  Use when: 用户提出请假、休假、请假条、病假、事假、年假等申请或咨询。
license: MIT
metadata:
  source: skill-dir
  tools:
    - run_skill_script_leave_management
---

# 智能请假管理 Skill

## 触发条件

当用户输入包含以下关键词或意图时触发：
- "请假"、"休假"、"请假条"、"请个假"
- "病假"、"事假"、"年假"、"调休"
- "我要请假"、"帮我请个假"、"申请休假"

## 可用脚本

### 提交请假申请（Mock）

- **工具名**：`run_skill_script_leave_management`（技能装配时自动注册，无需额外声明）
- **调用方式**：`script` 固定传 `submit_leave_request.py`，参数按顺序放进 `args` 数组
- **参数**：

| 参数 | 必填 | 说明 |
|------|------|------|
| `--start-time` | 是 | 请假开始时间，`YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM` |
| `--end-time` | 是 | 请假结束时间，格式同上 |
| `--leave-type` | 否 | `annual`（年假）、`sick`（病假）、`personal`（事假）、`other`（其他），默认 `annual` |
| `--reason` | 否 | 请假原因，默认空字符串 |

- **调用示例**：

```json
{
  "script": "submit_leave_request.py",
  "args": ["--start-time", "2026-11-05", "--end-time", "2026-11-07", "--leave-type", "annual", "--reason", "个人事务"]
}
```

- **申请人**：脚本自动读取会话参数 `FINX_USER_ID`，**不要通过 args 传身份**。
- **天数口径**：按自然日、含首尾计算（11-05 至 11-07 记为 3 天）。
- **审批规则（Mock，每次调用独立计算、不持久化）**：
  - 余额足够且不超过 7 天 → `approved`（审批通过）
  - 余额足够但超过 7 天 → `pending`（转部门负责人人工审批）
  - 余额不足 → `rejected`（审批拒绝，`success=false`）
  - 初始余额：年假 10 天、病假 10 天、事假 5 天

**返回值示例**：

```json
{
    "success": true,
    "application_id": "LEAVE-20261104-0001",
    "applicant": "zhangsan",
    "status": "approved",
    "status_text": "审批通过",
    "start_time": "2026-11-05",
    "end_time": "2026-11-07",
    "duration_days": 3,
    "leave_type": "annual",
    "reason": "个人事务",
    "remaining_balance": {
        "annual": 7,
        "sick": 10,
        "personal": 5
    },
    "approver": "直属主管",
    "message": "您的 3 天年假申请已审批通过，请安排好工作交接。"
}
```

## 执行流程

```
用户发起请假请求
       ↓
提取请假开始时间、结束时间、请假类型与原因（相对时间先折算成具体日期）
       ↓
调用 run_skill_script_leave_management（script=submit_leave_request.py）
       ↓
根据返回 JSON 生成友好回复；rejected / pending 需说明原因
```

## 输出要求

1. **时间推断**：若用户只说了"明天"、"下周一"等相对时间，请先基于当前时间推断具体日期，再调用脚本。
2. **信息补全**：若用户未说明请假类型，默认按 `annual`（年假）处理；若未说明原因，可保持为空或简单备注。
3. **结果展示**：将返回的审批状态、申请单号、请假天数、假期余额等关键信息以清晰格式告知用户。
4. **异常处理**：若脚本返回 `status=rejected` 或 `success=false`，需向用户说明原因并引导补充信息。

## 使用示例

### 示例 1：请年假

**用户输入**: "我想请 11 月 5 日到 11 月 7 日的年假"

**调用参数**:
```json
{
    "script": "submit_leave_request.py",
    "args": ["--start-time", "2026-11-05", "--end-time", "2026-11-07", "--leave-type", "annual", "--reason", ""]
}
```

**回复示例**:
```markdown
已为您提交年假申请：

- 申请单号：LEAVE-20261104-0001
- 请假时间：2026-11-05 至 2026-11-07（共 3 天）
- 审批状态：审批通过
- 剩余假期：年假 7 天、病假 10 天、事假 5 天

请提前做好工作交接，祝您假期愉快！
```

### 示例 2：请病假

**用户输入**: "我今天身体不舒服，想请一天病假"

**调用参数**:
```json
{
    "script": "submit_leave_request.py",
    "args": ["--start-time", "2026-11-04", "--end-time", "2026-11-04", "--leave-type", "sick", "--reason", "身体不舒服"]
}
```

### 示例 3：余额不足（异常分支）

**用户输入**: "帮我请 20 天年假"

**调用参数**:
```json
{
    "script": "submit_leave_request.py",
    "args": ["--start-time", "2026-11-10", "--end-time", "2026-11-29", "--leave-type", "annual", "--reason", "长途旅行"]
}
```

**预期返回**：`status=rejected`、`success=false`，`message` 说明"年假余额不足：本次申请 20 天，剩余 10 天"。
此时应把拒绝原因如实告知用户，不要改口说已通过。

## 注意事项

1. **必须执行脚本**：处理请假申请时必须通过 `run_skill_script_leave_management` 调用
   `submit_leave_request.py`，不要直接编造审批结果。
2. **参数形式**：所有参数都是 `--参数名 值` 的形式，按顺序放进 `args` 数组；不要传 JSON 字符串。
3. **错误重试**：脚本以 `[error] ...` 打印到 stderr 且退出码非 0 时（如日期格式错误、结束早于开始），
   按提示修正参数后重试一次。
4. **余额说明**：假期余额为 Mock 数据，仅用于演示流程，不代表真实账户信息。
5. **唯一提交**：同一请假申请（同类型 + 同一时间区间）在本会话内只允许调用一次
   `submit_leave_request.py`。确认续跑、核对状态或补充说明时，直接复述上一次脚本返回的
   单号与审批状态，不要再次提交——脚本不落盘，重复调用会生成**新的申请单号**，
   造成员工重复请假。
