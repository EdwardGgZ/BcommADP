# Change: 会话归档版本化与原子提交

## Why

当前 stage-out 按文件逐个直接覆盖会话归档键下的对象；一旦中途写失败、
副本崩溃或并发归还，归档会留下部分旧文件与部分新文件的混合状态。下次
stage-in 会把混合文件恢复进沙箱，造成会话数据污染，且已删除文件在归档中
永久残留。

## What Changes

- `SessionArchiveStore` 增加 `begin_write(key)` 返回版本化写入器
  `SessionArchiveWriter`（`put/commit/abort`）。
- 归档存储改为版本布局：每次 stage-out 写入隐藏版本前缀，全部文件成功
  后原子切换当前版本指针，再清理旧版本；中途失败丢弃未提交版本，旧版本
  保持完整可见。
- `LocalDirArchiveStore` 使用 `.versions/<version>/` 与 `.current` 原子替换；
  `S3ArchiveStore` 使用 `.versions/<version>/` 对象前缀与 `.current` 对象。
- `SlotPool` 与 `SessionSlotWorkspace` 的 stage-out 路径统一经写入器提交
  当前工作区完整快照（不再把已删除文件留在旧归档中）。
- 直接 `put/get/list/delete/delete_prefix` 保持可用，读写当前提交版本。
- 补充版本原子提交、未提交版本隔离、stage-out 完整快照与失败保留旧归档测试。

## Impact

- `src/bocomadp/adapters/bocomagent/session_slot/session_archive.py`
- `src/bocomadp/adapters/bocomagent/session_slot/slot_pool.py`
- `src/bocomadp/adapters/bocomagent/session_slot/session_slot_workspace.py`
- 测试：`tests/test_bocomadp_session_archive.py`、`tests/test_bocomadp_slot_pool.py`
- 不改 SDK whl 与平台管理态表结构。
