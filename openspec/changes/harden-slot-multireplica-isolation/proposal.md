# Change: 加固槽位多副本隔离与失败回滚

## Why

槽位账本迁移到 Redis 后，多个平台副本共享槽位状态，但各副本仍保有本地
`SessionSlotWorkspace` 会话缓存与后端 manager 的 workspace 缓存。槽位归还后
再次分配或跨副本切换时，本地缓存可能命中上一世代/上一用户的 workspace；
长工作区 stage-out 可能超过槽位锁租约；acquire 后初始化失败会残留会话绑定与
配额占用；DEGRADED 槽位重建未清理会话元数据。这些问题会导致跨用户数据泄漏、
槽位不可用或账本状态残留。

## What Changes

- 槽位引入 `generation` 世代字段，随新会话分配、归还复位、重建成功与回滚
  递增；会话元数据携带世代。
- `SessionSlotWorkspace` 以账本世代/slot 为权威校验本地会话缓存，不一致时
  驱逐本地缓存与 manager workspace 缓存，并向后端传递 `physical_generation`。
- K8s SharedPvc 与本地 Docker manager 缓存按
  `(physical_owner, physical_generation)` 签名校验，新增 `evict_workspace()`。
- 槽位操作锁在 stage-out/清空/重建期间周期续租；最终提交 token 不匹配时
  抛出 `SlotReclaimError`，不再静默忽略。
- `acquire` 后 `get_workspace` 或 stage-in 失败时执行会话回滚：清理半成品
  并释放槽位；清理失败转 DEGRADED 交由 rebuild 清理。
- DEGRADED 时保留会话与元数据，成功 rebuild 时统一清理；归还失败不再提前
  丢弃清理所需的会话信息。

## Impact

- `src/bocomadp/adapters/bocomagent/session_slot/slot_ledger.py`
- `src/bocomadp/adapters/bocomagent/session_slot/slot_pool.py`
- `src/bocomadp/adapters/bocomagent/session_slot/session_slot_workspace.py`
- `src/bocomadp/adapters/bocomagent/workspace/shared_pvc_workspace.py`
- `src/bocomadp/adapters/bocomagent/workspace/local_docker_workspace.py`
- 对应槽位账本/池/接入层/工作区 manager 测试
- 不改 SDK whl、不改框架运行态与 6 张管理态表结构。
