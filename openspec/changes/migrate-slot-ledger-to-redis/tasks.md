# 实施清单

- [x] 开变更并写 proposal/design/spec
- [x] 新增 `slot_ledger.py`：状态模型 + 内存/Redis 共享状态机 + 乐观事务
- [x] `SlotPool` 改为通过账本执行 acquire/release/sweep/rebuild/touch/snapshot
- [x] `SessionSlotWorkspace` 接入账本配置，支持跨副本会话元数据恢复
- [x] `SlotReleaseMiddleware` 心跳同时刷新槽位账本活跃时间
- [x] 部署参数与 `.env.example` / `.env.prd` 文档同步
- [x] 补充内存/Redis 双实现、双副本共享账本与并发占位测试
- [x] 全量验证（pytest / compileall / openspec validate / SDK 边界）
