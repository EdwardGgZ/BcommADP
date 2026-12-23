# 实施清单

- [x] 开变更并写 proposal/design/spec
- [x] Redis 键改为共享 hash tag 以兼容 Redis Cluster 事务
- [x] 预热租约续租、过期恢复、`finish_prewarm` 布尔返回值
- [x] `SlotPool`/`SessionSlotWorkspace` 终态提交返回值检查与告警
- [x] 账本 `health_check` 与启动预热探活、操作/状态指标 `metrics()`
- [x] 新增真实 Redis 集成测试（本机不可达自动跳过）
- [x] 修正已有 OpenSpec `MODIFIED` 增量归档阻断
- [x] 全量验证（pytest / compileall / openspec validate / SDK 边界）
