# 变更提案：以容器配额统一并发控制

## 为什么做

当前并发控制由两套互相脱节的变量描述：

- 逻辑闸机：`global_max_running`(10)、`max_running_per_user`(3)、`debug_pool_max_running`(2)、目标级 `max_running`，是 Redis ZSET 三维租约的"对话路数"；
- 物理池：`business_pool_max_active_pods`(15)、`debug_pool_max_active_pods`(2)、目标级 `max_active_pods`、`ADP_SESSION_SLOT_SLOTS`(8)，是沙箱容器/Pod 数。

两者没有任何交叉约束，导致全局上限 10 与槽位 8 错配：第 9/10 路对话过了闸机却抢不到容器，触发 `SlotCapacityError`。同时变量过多、口径不一，运维和前端都难以理解"到底限制的是什么"。

## 做什么

把"并发上限"统一为**容器数**：一个容器就是一个并发单元，一个用户在一个场景的多个对话粘滞在同一容器。收敛为极少数变量：

- `max_containers`：全局物理容器总数（生产 80），**启动时一次性全预热**；
- `debug_containers`：调试池容器配额；
- 场景 `containers`：每个业务场景（智能体/编排）独占的容器配额；
- `per_user_sessions`：同一用户同一智能体单容器会话数上限（默认 3，满上限分配到新容器）。

唯一容量约束：`debug_containers + Σ场景containers ≤ max_containers`。用途配额和场景配额都可随时调整，调整只改逻辑归属，不重建/重启容器。新增场景只能使用空闲配额，不能抢占其他场景，除非先调小其他场景。

## 影响面

- 配置层 `config.py`：变量收敛，默认按 ENV 给（sit 10/8，prd 80/2）。
- 并发真源 `concurrency_config.py`：场景配置两字段合并为 `containers`；全局配置收敛；容量校验改为统一预算。
- HTTP 契约 `products/usage.py`：请求/响应字段收敛。
- 容器池 `session_slot/slot_pool.py`、`session_slot_workspace.py`：按 `owner + 配额` 分配容器，粘滞复用。
- 闸机 `chat_concurrency_guard.py`：目标/全局维度由容器配额承担，仅保留用户级防刷维度。
- 部署参数 `deploy/.env*`：环境变量收敛。
- 配套测试与 OpenSpec 规格。

## 非目标

- 不改 SDK whl、不改框架运行态与 6 张管理态表结构。
- 不引入 dev/prod 业务代码分支；默认值按 ENV 由部署参数给出。
- 不改变沙箱内 SDK 读写语义、会话归档/归还的数据流。
