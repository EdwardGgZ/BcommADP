# 技术设计：以容器配额统一并发控制

## 1. 模型定义：并发上限 = 容器数

一个容器（本地 Docker 容器 / K8s Pod）就是一个并发单元。一个用户在一个场景（智能体或编排）里可以同时开多个对话，但都在**他已占用的那个容器**里跑，粘滞复用；容器数决定的是"能同时容纳多少个用户的运行目标"，而不是"每秒多少路请求"。

物理容器启动时一次性全预热到 `max_containers`，按用途做**逻辑分区**（不是物理分组）：

```
物理容器池（max_containers 个，启动全预热，session-slot:0 .. N-1）
├── 调试用途配额 debug_containers   —— 所有未发布智能体的调试会话共享
└── 业务用途配额 = max_containers - debug_containers
    ├── 场景 A 配额 containers=a 个（agent_code / orchestration:code）
    ├── 场景 B 配额 containers=b 个
    └── 未分配空闲 = 业务配额 - Σ场景配额（预留给新场景审批分配）
```

约束只有一个：

```
debug_containers + Σ(每个场景 containers) ≤ max_containers
```

用途配额、场景配额都可随时调整；调整只改逻辑归属和闸门计数，**不重建、不重启容器**——物理容器始终是那 `max_containers` 个。

## 2. 变量收敛对照表

| 旧变量（删除） | 新变量 | 说明 |
| --- | --- | --- |
| `global_max_running`(10) | `max_containers` | 全局硬上限 = 物理容器总数，启动全预热 |
| `business_pool_max_active_pods`(15) | 由 `max_containers - debug_containers` 推导 | 不再是独立变量 |
| `debug_pool_max_active_pods`(2) | `debug_containers` | 调试池容器配额 |
| `debug_pool_max_running`(2) | 删除 | 并发上限即容器数，不再单独限"路数" |
| `max_running_per_user`(3) | `per_user_sessions` | 仅保留为单用户防刷维度，与容器配额正交 |
| 目标 `max_running` + `max_active_pods` | 目标 `containers`（单字段） | 场景并发上限 = 容器数，两字段合一 |
| `ADP_SESSION_SLOT_SLOTS`(8) | 由 `max_containers` 推导 | 槽位数 = 容器总数 |

最终全局只剩 3 个变量：`max_containers` / `debug_containers` / `per_user_sessions`；场景级 1 个：`containers`。

默认值按 ENV 由部署参数给出，代码内无 dev/prod 业务分支：

- sit：`max_containers=10`、`debug_containers=8`、`per_user_sessions=0`（不限）
- prd：`max_containers=80`、`debug_containers=2`、`per_user_sessions=0`（不限）

## 3. 并发控制逻辑（从头到尾）

### 3.1 会话创建：判定归属
`POST /api/sessions` 时，中间件按编排头 / `agentCode` 解析目标，写入 `session_targets`：

- 编排目标 → `pool_class=business`、`owner=orchestration:{intent_type}`；
- 已发布智能体 → `pool_class=business`、`owner={agent_code}`；
- 未发布智能体 → `pool_class=debug`、`owner=debug`（调试池全局共享一个配额，不再按 user 拆 owner）。

### 3.2 消息请求：三级闸门
`POST /api/sessions/{id}/messages` 按序过闸，任一不过返回 `{status:"throttled", reason, message}`：

1. **用户级防刷**（`per_user_sessions`）：单用户同时进行的对话数上限，0 = 不限。沿用 Redis ZSET 租约原子占位/续租/释放，**只保留 user 这一个维度**。
2. **场景/调试容器配额闸门**：这是真正的并发上限。
   - 业务会话：目标场景当前已占用容器数 < 该场景 `containers` → 放行；否则 `reason=agent/orchestration`。
   - 调试会话：调试池当前已占用容器数 < `debug_containers` → 放行；否则 `reason=debug`。
3. **容器分配**：闸门通过后，从物理池取一个容器——粘滞命中（同 owner 同 user）优先复用，否则取一个空闲容器并按配额记账。

闸门（逻辑配额）与容器分配（物理槽位）在同一把锁/同一原子操作内完成，杜绝"过了闸机抢不到容器"的错配。

### 3.3 执行与归还
- 请求期间租约周期续租；SSE/JSON 响应结束释放用户级名额。
- 会话删除 / 超时：stage-out 归档 → 清空会话子树 → 该会话从容器解绑；容器上无其他会话时归还为空闲，**配额计数回退**。
- 同一容器上同一用户的多个会话并存，按 `session_id` 分目录软隔离。

### 3.4 配额调整（不影响物理容器）
- 调大场景 B：校验 `debug_containers + Σ场景 ≤ max_containers`，通过则更新 B 的 `containers`，闸门计数上限立即生效；容器池不重建。
- 调小场景 A：更新 A 的 `containers`；A 当前占用超过新配额时**不驱逐**已有会话，只在归还后自然回落（软约束，避免中断用户）；已释放的配额可被新场景审批使用。
- 新增场景导入：只能分配 `max_containers - debug_containers - Σ现有场景` 的空闲配额；为 0 时拒绝，提示先调小其他场景。

## 4. 容器管理逻辑

### 4.1 全预热
启动时 `WorkspacePrewarmStartup` 按 `max_containers` 建满容器/Pod 并预热网关，`physical_owner=session-slot:{i}`。槽位到容器的映射稳定（索引 i 固定对应一个容器），因此配额调整不涉及容器增删。

### 4.2 粘滞与复用
`SlotPool` 的每个槽位记录当前 `owner`（业务目标或 debug）与 `owner_user`：

- 粘滞命中：同 `owner` + 同 `user` 的会话命中原槽位，直接复用（同一用户多个对话落同一容器）；
- 空闲槽：粘滞未命中时取一个 IDLE 槽位，绑定 owner/user；
- 超时槽：其他用户空闲超时的槽位先归还再占用；
- 全部占用或 DEGRADED：抛 `SlotCapacityError`——但有了配额闸门，正常路径不会走到这里。

### 4.3 归还闸门
归还按序：stage-out 成功 → 停 agent/网关 → 清空会话子树 → 槽位转 IDLE、配额计数回退。任一步失败转 DEGRADED 不复用，等待重建。

### 4.4 配置键与物理键分离
- 配置归属键（配额闸门计数用）：业务=裸 `agent_code` / `orchestration:*`，调试=`debug`（全局共享）。
- 物理归属键（PVC/Pod 命名）：`session-slot:{i}`，与配额键解耦——这正是"用途可改、容器不动"的关键。

## 5. 具体实例分析

### 5.1 生产环境（max_containers=80, debug_containers=2）
启动时预热 80 个容器 `session-slot:0..79`。业务配额 = 80 - 2 = 78。

初始并发配置：
- 智能体 `客服A` containers=10
- 智能体 `报表B` containers=20
- 编排 `INTENT.DEAL` containers=8
- 已分配 = 38，空闲业务配额 = 78 - 38 = 40

**同用户多对话**：用户 alice 对 `客服A` 连开 3 个对话。第 1 个对话占一个空闲容器（如 slot:3），后 2 个粘滞命中 slot:3。`客服A` 占用计数 = 1（按用户占容器计，不是按对话数），仍可容纳另外 9 个用户。

**新场景导入**：审核员导入 `风控C` 申请 containers=15。校验 38 + 15 = 53 ≤ 78 → 通过，分配空闲配额。此时空闲 = 25。

**配额耗尽后拒绝**：再导入 `营销D` 申请 containers=30，校验 53 + 30 = 83 > 78 → 拒绝，提示"业务配额剩余 25，请先调小其他场景"。`营销D` 无法抢占 `客服A`/`报表B` 已占用的容器。

**调小释放**：审核员把 `报表B` 从 20 调到 5，释放 15 个配额，空闲回到 25 + 15 = 40。`营销D` 改为 containers=30 后校验：已分配 38 - 15 = 23，23 + 30 = 53 ≤ 78 → 通过，分配后空闲 = 25。全程 80 个容器不动、不重启。

**调试会话**：未发布智能体 `draft` 的调试会话走 `debug` 配额。生产调试配额=2，同时最多 2 个用户的调试会话（各自粘滞一个容器）；第 3 个用户调试被拒，不影响业务场景。

**软约束不驱逐**：`客服A` 从 10 调到 3，但当前已有 8 个用户各占一个容器。不驱逐这 8 个用户；等他们结束归还后，占用自然降到 3 以下，期间 `客服A` 不再接受新用户。

### 5.2 测试环境（max_containers=10, debug_containers=8）
预热 10 个容器。业务配额 = 2，调试配额 = 8。开发者创建的智能体大多未发布，调试会话共享 8 个容器；已发布智能体业务池仅 2 个容器，符合测试以开发调试为主的定位。

## 6. 数据流与热层

### 6.1 真源（单一）
- 全局配置：域 `concurrency_settings` 单行 `id=platform`，字段 `max_containers` / `debug_containers` / `per_user_sessions`。
- 场景配置：域 `concurrency_limits`，一条记录一个 `(target_type, target_code)`，字段 `containers`。

### 6.2 热层（Redis）
- 全局：`agentscope:chat_concurrency:global` hash 存 3 个全局字段，供闸机用户维度读取（0=不限）。
- 场景：`agentscope:pool:{owner}.containers` 存场景容器配额，供容器配额闸门读取。
- 写入路径：真源落库 → 尽力同步热层 → 缓存失效；启动 `sync_runtime` 全量回填。Redis 异常不回滚真源。

### 6.3 读取侧
- 用户级闸机读全局热层 `per_user_sessions`。
- 容器配额闸门读场景热层 `containers` 与调试全局字段 `debug_containers`。
- 容器占用计数由进程内 `SlotPool` 按 owner 维护（单实例口径；多副本场景由 Redis 集中账本兜底，见风险）。

## 7. 风险与回滚

- **多副本一致性**：`SlotPool` 占用计数当前是进程内账本。多副本部署时各副本视图不一致——沿用研究变更的 Redis 集中账本方案作为后续增强；本期单实例口径，与现状一致。
- **软约束窗口**：调小配额后占用可能短暂超过新配额（不驱逐在途会话）。这是刻意选择，避免中断用户；接受短暂的"超配"，随归还收敛。
- **全预热成本**：生产 80 个容器启动时一次性创建，有冷启动资源开销；换取的是零首个用户冷启动延迟与配额调整不动容器。
- **回滚**：全部改动集中在适配层与平台配置，还原本变更文件即可；不改 SDK whl、不改管理态表结构。旧 `max_running`/`max_active_pods` 数据行由迁移逻辑单向读取兼容，不回写。

## 8. 实施顺序

1. 配置层 `config.py`：变量收敛 + ENV 默认值。
2. 并发真源 `concurrency_config.py`：字段收敛 + 统一容量校验 + 热层。
3. HTTP 契约 `usage.py`：请求/响应字段收敛。
4. 容器池 `slot_pool.py` / `session_slot_workspace.py`：按 owner + 配额分配、粘滞、全预热。
5. 闸机 `chat_concurrency_guard.py`：仅保留用户维度 + 容器配额闸门接入。
6. 部署参数与文档、测试。
