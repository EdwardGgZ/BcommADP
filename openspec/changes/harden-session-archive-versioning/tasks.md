# 实施清单

- [x] 开变更并写 proposal/design/spec
- [x] `SessionArchiveStore` 增加 `begin_write` 与 `SessionArchiveWriter` 端口
- [x] `LocalDirArchiveStore` 版本目录 + `.current` 原子替换 + 旧版本清理
- [x] `S3ArchiveStore` 版本前缀 + `.current` 对象与分页清理
- [x] `SlotPool` 与 `SessionSlotWorkspace` stage-out 改经版本写入器 commit/abort
- [x] 直接 `put/get/list/delete/delete_prefix` 兼容当前版本语义
- [x] 补充版本原子提交、隔离与 stage-out 失败回滚测试
- [x] 全量验证（pytest / compileall / openspec validate / SDK 边界）
