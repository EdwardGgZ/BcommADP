# Design: 槽位账本运维可观测与 Redis Cluster 兼容

## 1. Redis Cluster 键布局

同一 tenant 的槽位哈希、会话元数据与预热租约必须参与同一 WATCH/MULTI 事务
或同 slot 操作，因此统一使用 Redis hash tag：

```text
{bocomadp:session-slot:<tenant>}:slots
{bocomadp:session-slot:<tenant>}:sessions
{bocomadp:session-slot:<tenant>}:prewarm
```

大括号内为同一 hash tag，Redis Cluster 下三键落在同一 slot；单机/代理 Redis
行为不变。代码保留 `_key_prefix` 供测试断言与键构造。

## 2. 预热租约续租与恢复

- `claim_prewarm(token, ttl)`：Redis `SET key token NX PX ttl*1000`；内存账本用
  注入 clock 校验过期。
- `renew_prewarm(token, ttl)`：仅当前 key 值等于 token 时 `PEXPIRE`（Redis
  使用 WATCH/MULTI 乐观事务；内存更新 `_prewarm_expires`）；token 不匹配或
  已过期返回 False。
- `finish_prewarm(token) -> bool`：仅当前持有 token 时删除/清空并返回 True；
  token 不再匹配返回 False，不误删接管者的租约。
- `SessionSlotWorkspace.prewarm`：
  1. 先 `health_check()` 探活账本，失败直接报错（启动阶段可见）；
  2. 领取租约失败说明另一副本正在预热，记录日志并返回 0；
  3. 启动周期续租任务（间隔 `max(lock_ttl / 3, 0.05)`）；续租失败/失去租约
     时设置 lost 事件，剩余槽位停止预热；
  4. `finally` 取消续租任务并 `finish_prewarm`；token 已失效只记录告警。
- 进程崩溃时租约按 TTL 过期，下一副本可重新领取并幂等重建全部槽位（manager
  get_workspace 对已存在容器/Pod 复用），实现部分预热失败后的恢复。

## 3. 终态提交返回值

- 成功路径（reclaim/session_release/rebuild）`finish_*` 返回 False 时抛
  `SlotReclaimError`（槽位锁已被其他副本接管）；`release` 领取归还锁返回
  None 但会话仍绑定（锁被占用）时同样抛 `SlotReclaimError` 并累计
  `release_failed`，不得静默丢弃归还请求。
- 异常降级路径调用 `finish_*(success=False)` 时检查返回值：若 token 失效记录
  告警，但不覆盖原始异常；槽位状态由实际持锁副本负责。
- `SlotPool` 所有预热相关方法（`claim_prewarm`/`renew_prewarm`/
  `finish_prewarm`/`health_check`）与账本端口一致返回明确布尔值。

## 4. 观测指标与探活

- `SlotLedger.health_check()`：内存账本返回 True；Redis 执行 `PING`。
- `SlotPool.metrics()` 返回操作计数与当前槽位状态计数：
  - `acquire_total/acquire_failed`、`release_total/release_failed`；
  - `sweep_total/sweep_reclaimed/sweep_failed`；
  - `rebuild_total/rebuild_failed`、`rollback_total/rollback_degraded`；
  - `lock_renew_failures`；
  - `slots_idle/slots_busy/slots_degraded`（读取账本快照）。
- `SessionSlotWorkspace.metrics()` / `health_check()` 透传，供运维排障与启动
  预热校验使用。

## 5. 真实 Redis 集成验证

新增 `tests/test_bocomadp_slot_ledger_redis.py`，优先读取
`ADP_TEST_REDIS_HOST/PORT/PASSWORD/DB`（回退 `REDIS_*`），本机 Redis 不可达
时自动跳过；测试使用唯一 tenant 隔离键并在 teardown 删除。覆盖双客户端共享
槽位/会话元数据、hash tag 键布局、预热租约续租与 token 校验、并发 acquire
原子性。

## 6. OpenSpec 归档修正

`featured-curation`、`role-model`、`runtime-pool-routing` 三个新能力规格此前
含有 `MODIFIED Requirements`，但对应主规格尚未归档存在，`openspec archive`
会拒绝。将这些需求并入各自 `ADDED Requirements` 段，保持语义不变后
`openspec validate --all --strict` 无归档阻断信息。
