# 规格增量：槽位账本 Redis 化

## ADDED Requirements

### Requirement: 多副本共享槽位账本
系统 MUST 在槽位模式开启时把槽位状态、会话绑定与槽位锁保存在 Redis，使多个
平台副本看到同一份槽位账本；槽位分配、配额计数、粘滞命中、归还与重建 MUST
通过原子操作完成，不得依赖单副本进程内存。

#### Scenario: 不同副本不会重复占用同一槽位
- GIVEN 两个平台副本共享同一 Redis 账本且存在空闲槽位
- WHEN 两个副本分别为不同用户申请槽位
- THEN 两个用户 MUST 落到不同槽位
- AND 两个副本的快照必须看到一致的槽位占用状态

#### Scenario: 场景配额跨副本生效
- GIVEN 场景 owner 的 `containers=1` 且副本 A 已为该场景占用一个槽位
- WHEN 副本 B 为该场景的另一用户申请槽位
- THEN 申请 MUST 被拒绝并返回配额用尽错误

### Requirement: 槽位操作互斥与租约
系统 MUST 为槽位归还、超时回收与 DEGRADED 重建获取带 token 与 TTL 的槽位锁，
只有持锁副本可以提交最终状态；并发副本遇到锁定槽位 MUST 跳过或等待，不得
重复执行归档/清空。

#### Scenario: 超时槽位只被一个副本回收
- GIVEN 某槽位已超过粘滞窗口且两个副本同时执行 sweep
- WHEN 两个副本分别尝试回收该槽位
- THEN 只有一个副本获得槽位锁并完成归档清空
- AND 另一个副本跳过该槽位且槽位状态只被提交一次

#### Scenario: 归还过程中槽位保持占用
- GIVEN 槽位上的最后一个会话正在执行 stage-out 与清空
- WHEN 另一副本在同一时刻申请槽位
- THEN 系统 MUST NOT 在该槽位完成归还前把新会话绑定到它

### Requirement: 跨副本会话恢复与长 run 保活
系统 MUST 在账本中保存会话的槽位、用户、agent 与 workspace_id 元数据，使
任一副本可恢复该会话的槽位工作区完成 stage-out 与清空；会话运行期心跳 MUST
刷新槽位 `last_active`，避免长 run 被其他副本 sweeper 误回收。

#### Scenario: 不同副本释放另一副本创建的会话
- GIVEN 会话由副本 A 创建并绑定槽位
- WHEN 会话删除请求落到副本 B
- THEN 副本 B MUST 从账本读取会话元数据并在同一槽位完成归档、清空与归位

#### Scenario: 长 run 心跳阻止超时回收
- GIVEN 槽位上的会话运行时间超过粘滞 TTL
- WHEN 运行期心跳持续刷新槽位活跃时间
- THEN 其他副本的 sweeper MUST NOT 回收该槽位

### Requirement: 账本后端可切换
系统 MUST 通过配置选择槽位账本后端，默认使用 Redis；内存后端 MUST 与 Redis
后端共享同一状态机语义，供单测与单副本显式降级使用。

#### Scenario: 测试环境使用内存账本
- GIVEN 配置 `ADP_SESSION_SLOT_LEDGER=memory`
- WHEN 槽位池执行占用、粘滞、归还与回收
- THEN 行为与 Redis 账本一致且不依赖外部 Redis
