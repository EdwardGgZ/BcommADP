# Design: 平台多副本槽位账本迁移到 Redis

## 1. 边界与目标

槽位模式需要跨副本共享的只有**调度状态**：

- 每个槽位的状态（idle / busy / degraded）、owner、owner_user、sessions、last_active；
- 会话到槽位的绑定与恢复 workspace 所需元数据（owner、agent、user、workspace_id）；
- 槽位操作互斥锁（释放/回收/重建/预热旁路）。

会话文件本身仍是运行时缓存，权威数据在 MinIO/S3 归档；K8s PVC/Pod 是集群
共享资源，任一平台副本可经 manager 重新挂载同一槽位。文件搬运钩子
（stage-in/out、清空）仍由 `SlotPool` 编排，不在 Redis 事务内持锁执行 I/O。

## 2. 账本端口

新增 `session_slot/slot_ledger.py`：

- `SlotState` / `Slot` 数据模型、`AcquireOutcome`、`SlotCapacityError`；
- 纯状态转移函数集中在账本模块，内存与 Redis 两个实现共用同一套状态机语义；
- `MemorySlotLedger`：进程内 `asyncio.Lock` + 槽位对象，供单测与
  `ADP_SESSION_SLOT_LEDGER=memory` 显式使用；
- `RedisSlotLedger`：使用 WATCH/MULTI 乐观事务原子更新槽位 hash 与会话 hash，
  所有状态变更在重试循环内提交；槽位锁以记录内 `lock/lock_expires` 字段表达，
  租约过期后可再次被认领，完成操作必须携带匹配 token，避免过期锁误提交。

状态键（按 tenant 隔离）：

```text
{prefix} = bocomadp:session-slot:{tenant}
{prefix}:slots      hash: slot_index -> JSON(slot state/sessions/lock)
{prefix}:sessions   hash: session_id -> JSON(slot/owner/agent/user/workspace_id)
```

Redis 侧时间使用 Redis `TIME`（可通过注入 `clock` 测试），不依赖各副本本地
时钟；所有槽位/会话字段在同一 WATCH 事务内读写，配额计数由槽位状态直接推导，
不维护独立计数开关，避免计数漂移。

## 3. 生命周期

`SlotPool` 作为编排层：

- `acquire`：调 ledger 原子执行「已有会话直接命中 → 同 owner+user 粘滞 →
  配额闸门 → 空闲槽位」；无空闲但存在超时槽位时返回 `need_reclaim`，由
  `SlotPool` 领取槽位锁执行 stage-out/停进程/清空，完成后 finish_reclaim 复位
  IDLE 再重试 acquire。
- `release`：先领取该会话所属槽位的锁并校验会话仍在；stage-out 该会话并清空
  会话子树；槽位无剩余会话时执行停进程/清空槽位；成功后 finish release
  移除会话并视剩余会话决定 IDLE/BUSY；任一步失败 finish 为 DEGRADED，不复用。
- `sweep`：各副本都可启动 sweeper，但同一超时槽位只有领到锁的副本能回收；
  其他副本跳过，避免重复清空。
- `rebuild`：只有 DEGRADED 槽位可领取锁，清空后复位 IDLE；失败保持 DEGRADED。
- `touch_session`：run 心跳刷新槽位 `last_active`，避免长 run 被其他副本
  sweeper 误回收；内存实现用注入 clock。

## 4. 跨副本会话恢复

`SessionSlotWorkspace` 的本地 `_session_meta` 只作为缓存；当本副本没有该会话
的本地引用（会话由其他副本创建，或本副本重启）时，从 ledger 的 `session_meta`
取 `user/agent/workspace_id`，以相同 `physical_owner=session-slot:{i}` 调
manager 重新挂载该槽位 Pod/容器，再执行 stage-out 与清空。这条路径同时覆盖
会话删除请求落到不同副本、以及平台重启后的归还。

## 5. 配置与失败策略

- `ADP_SESSION_SLOT_LEDGER`：`redis`（默认）或 `memory`；
- Redis 连接复用 `REDIS_HOST/REDIS_PORT/REDIS_PASSWORD/REDIS_DB`；
- `ADP_SESSION_SLOT_LOCK_TTL`：槽位操作租约，默认 1800 秒；
- Redis 不可用时槽位获取/释放失败直接报错（不静默降级内存账本，避免多副本
  各写各的）；本地单测通过 `memory` 显式启用内存账本；
- 单副本部署仍走 Redis 账本，状态同时具备跨副本可见性与重启后可观测性。

## 6. 风险与回滚

- 乐观事务在并发冲突时重试；槽位状态更新粒度小，冲突窗口有限。
- 槽位锁持有期间执行 stage-out/清空，锁 TTL 需覆盖大文件归档耗时；超时后
  可能被其他副本重新认领，finish token 校验会拒绝旧持有者提交。
- 回滚仅需恢复适配层代码与配置；Redis 槽位键按 tenant 隔离，可清理后回退
  内存实现（单副本）。
