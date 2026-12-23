# Design: 槽位多副本隔离与失败回滚

## 1. 世代与缓存一致性

账本 `Slot` 与 `meta` 增加整数 `generation`，单调递增：

- 空闲槽位分配给新会话（`apply_acquire`）时递增；
- 回收成功（`apply_finish_reclaim`）、最后会话释放成功
  （`apply_finish_session_release`）、重建成功（`apply_finish_rebuild`）时递增；
- `rollback_acquire` 清理成功并使槽位回到 IDLE 时递增。

`SessionSlotWorkspace.get_workspace` 与 `_resolve_workspace` 以账本
`session_meta` 为权威，与本地 `_session_meta` 的 `(slot, generation)` 比较；
不一致则丢弃本地 workspace 引用与会话元数据，调用 manager
`evict_workspace(workspace_id)`，再以新的 `physical_generation` 重新挂载。
本地 `_session_meta` 保存 `{slot, generation, user, agent, workspace_id}`。

manager 缓存签名与失效：

- K8s `SharedPvcK8sWorkspaceManager` / `LocalDockerPoolManager` 维护
  `_cache_signatures[workspace_id] = (physical_owner, physical_generation)`；
- `get_workspace` 命中缓存前校验签名，不一致则 pop、关闭旧 workspace 后重建；
- 新增 `async def evict_workspace(workspace_id)` 供接入层跨副本驱逐。

## 2. 操作锁续租与提交语义

`SlotPool._hold_operation_lock(index, token)` 异步上下文管理器在持锁执行期间
每隔 `max(lock_ttl / 3, 0.05)` 调用 `ledger.renew_operation_lock`；续租失败
记录 warning，最终由 `finish_*` 的 token 校验判定。`finish_reclaim`、
`finish_session_release`、`finish_rebuild` 成功分支返回 `False` 表示锁已失效/
被抢占，此时抛出 `SlotReclaimError`，不再仅 warning。

## 3. acquire 失败回滚

`SessionSlotWorkspace.get_workspace` 在初始化失败时调用
`SlotPool.rollback_session(session, clear_files=...)`：

1. 读取账本会话元数据定位槽位；
2. `clear_files=True` 时经既有清空钩子清理半成品；清理失败则
   `mark_degraded=True`；manager 获取失败属于新绑定且尚未写入会话文件，
   传 `clear_files=False` 仅释放账本占用，避免清理钩子二次触发同样的
   workspace 获取失败；
3. `apply_rollback_acquire` 移除非降级会话并复位空槽位；清理失败时置
   DEGRADED 并保留会话记录，rebuild 成功时统一清理 `sessions` 元数据；
4. 已绑定会话（`already_bound=True`）重新获取 workspace 失败时不回滚既有
   绑定与文件，避免临时故障误清运行期工作区。

## 4. DEGRADED 槽位绑定一致性与重建清理

保留降级槽位会话记录期间，同一 `session_id` 不得改绑到其他槽位，避免旧槽位
rebuild 清理误删新绑定/新目录：

- `apply_acquire` 发现会话元数据指向 DEGRADED 槽位时返回
  `AcquireOutcome("need_rebuild", slot=...)`，不提前移除会话元数据；
  `SlotPool.acquire` 先重建该槽位再重试分配。
- `apply_claim_session_release` 对 DEGRADED 槽位保留会话元数据返回 None；
  `SlotPool.release` 识别该状态后不按“锁竞争”抛错，交由 rebuild 统一清理。
- `apply_finish_rebuild` 仅清理 `meta["slot"] == index` 的会话元数据，防止
  异常历史数据误删其他槽位的新绑定。

## 5. DEGRADED 清理数据保持

`apply_finish_reclaim(success=False)` 与
`apply_finish_session_release(success=False)` 置 DEGRADED 时不再清空
`slot.sessions` 与账本会话元数据；成功 rebuild 通过
`apply_finish_rebuild(sessions=...)` 清理该槽位全部会话元数据。

## 6. 兼容与风险

- 旧报文缺少 `generation` 时默认 0，Redis 旧槽位数据可平滑读取；
- 缓存签名仅在槽位/物理归属存在时变化，非槽位路径 `physical_generation`
  缺省为 0，保持原有缓存行为；
- 回滚仅涉及适配层代码，无存储 schema 变更。
