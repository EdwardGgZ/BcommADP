# Change: 加固槽位账本运维可观测与 Redis Cluster 兼容

## Why

槽位账本已由多副本共享，但在生产 Redis Cluster / 长时间预热 / 故障排障场景仍
存在缺口：槽位多键未使用 hash tag 会导致 WATCH/MULTI 跨 slot 失败；预热租约
不续租，长预热可能中途过期被其他副本接管后两边并发预热；预热与终态提交返回值
未显式处理；缺少账本探活与操作计数指标，启动或故障时难以判断账本/槽位状态；
真实 Redis 行为也缺少集成测试覆盖。另有部分 OpenSpec 变更对不存在的主规格使用
`MODIFIED` 增量，归档会被拒绝。

## What Changes

- Redis 槽位账本键改为共享 hash tag：`{bocomadp:session-slot:<tenant>}:slots`、
  `:sessions`、`:prewarm`，满足 Redis Cluster 多键事务要求。
- 预热租约增加续租 `renew_prewarm(token, ttl)`：预热期间周期续租，租约丢失/
  过期时停止剩余槽位，由其他副本在过期后重新领取并恢复未完成预热；失败正常
  释放租约；`finish_prewarm` 返回是否仍持有租约。
- 所有终态提交返回值显式处理：成功路径 token 失效抛 `SlotReclaimError`；
  失败/降级路径提交未生效记录告警，避免误解锁/丢失状态。
- 增加 `health_check()` 账本连通性探活并在预热启动前校验；`SlotPool`/
  `SessionSlotWorkspace` 暴露 `metrics()` 操作计数与槽位状态计数。
- 新增真实 Redis 集成测试（不可达自动跳过），验证双客户端共享状态、并发占位
  原子性与 hash tag 键布局。
- 修正既有 OpenSpec 变更中针对不存在主规格的 `MODIFIED` 增量为 `ADDED`，
  使 `openspec validate --all --strict` 无归档阻断告警。

## Impact

- `src/bocomadp/adapters/bocomagent/session_slot/slot_ledger.py`
- `src/bocomadp/adapters/bocomagent/session_slot/slot_pool.py`
- `src/bocomadp/adapters/bocomagent/session_slot/session_slot_workspace.py`
- `tests/test_bocomadp_slot_ledger.py`、`tests/test_bocomadp_slot_pool.py`、
  `tests/test_bocomadp_session_slot_workspace.py`、
  `tests/test_bocomadp_slot_ledger_redis.py`（新增）
- `openspec/changes/introduce-debug-pool-and-role-separation/specs/*/spec.md`
- 不改 SDK whl、平台管理态表结构与槽位账本业务语义。
