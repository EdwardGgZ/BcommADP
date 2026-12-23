# 规格增量：槽位多副本隔离与失败回滚

## ADDED Requirements

### Requirement: 槽位世代与本地缓存驱逐
系统 MUST 为槽位维护递增世代并写入会话元数据；平台副本在恢复或重新激活
会话时 MUST 以账本元数据为权威校验本地 workspace/会话缓存，世代或槽位不
一致时 MUST 驱逐本地缓存与后端 manager 缓存，再按新世代重新挂载。

#### Scenario: 跨副本归还后本副本不再复用旧 workspace
- GIVEN 副本 A 与副本 B 共享槽位账本，且副本 A 已缓存会话 s1 的 workspace
- WHEN 副本 B 归还 s1 后槽位被重新分配且世代递增
- THEN 副本 A 再次激活 s1 时 MUST 驱逐旧缓存并向 manager 传入新世代
- AND manager 不得返回上一世代的 workspace 对象

#### Scenario: manager 缓存拒绝过时世代
- GIVEN manager 缓存中存在 workspace_id 对应旧 `(physical_owner, generation)` 的 workspace
- WHEN 以新的槽位或世代调用 `get_workspace`
- THEN manager MUST 关闭旧 workspace 并按新签名创建/返回新 workspace

### Requirement: 槽位操作锁续租与提交校验
系统 MUST 在归还、超时回收与 DEGRADED 重建持锁期间周期续租槽位操作锁；
最终提交时 token 不匹配（锁失效或被抢占）MUST 返回失败并抛出归还错误，
不得静默视为成功。

#### Scenario: 长 stage-out 期间锁被续租
- GIVEN 槽位锁租约短于大工作区 stage-out 耗时
- WHEN 副本执行归还并持续持有锁
- THEN 副本 MUST 在租约到期前续租
- AND 其他副本不得抢占该槽位

#### Scenario: 锁被抢占后提交失败
- GIVEN 归还执行期间槽位锁 token 已变化
- WHEN 副本调用完成提交
- THEN 提交 MUST 失败且调用方收到 `SlotReclaimError`

### Requirement: acquire 失败回滚
系统 MUST 在 `acquire` 之后的 workspace 获取或 stage-in 失败时清理半成品并
释放会话绑定；若清理失败 MUST 将槽位置为 DEGRADED 并保留会话元数据供重建
清理，不得泄漏配额占用或残留半成品目录。

#### Scenario: 初始化失败释放槽位额度
- GIVEN 槽位池存在空闲槽位且后端首次获取 workspace 失败
- WHEN 会话激活失败
- THEN 该会话绑定 MUST 被移除且槽位恢复 IDLE
- AND 后续其他会话仍可使用该槽位额度

#### Scenario: 回滚清理失败转 DEGRADED
- GIVEN acquire 已绑定槽位但清空半成品时钩子抛错
- WHEN 回滚执行
- THEN 槽位 MUST 置为 DEGRADED 并保留该会话
- AND rebuild 成功后 MUST 清理会话元数据并复位 IDLE

#### Scenario: 降级槽位上的会话重试先重建
- GIVEN 会话元数据绑定在 DEGRADED 槽位
- WHEN 同一会话再次申请槽位
- THEN 系统 MUST 先重建该槽位并清理会话后再重新分配
- AND 重建完成前 MUST NOT 将该会话改绑到其他槽位或误删其元数据
