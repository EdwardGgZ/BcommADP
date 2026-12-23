# 实施清单

- [x] 开变更并写 proposal/design/spec
- [x] 槽位账本增加 `generation`、操作锁续租与 `rollback_acquire`
- [x] DEGRADED 保留会话/元数据，rebuild 成功统一清理
- [x] `SlotPool` 锁续租与 finish 失败抛错、`rollback_session` 回滚
- [x] `SessionSlotWorkspace` 世代校验、manager 驱逐与 acquire 失败回滚
- [x] K8s / 本地 Docker manager 缓存签名校验与 `evict_workspace`
- [x] 补充回滚、世代驱逐、续租、提交失败与 DEGRADED 清理测试
- [x] 全量验证（pytest / compileall / openspec validate / SDK 边界）
