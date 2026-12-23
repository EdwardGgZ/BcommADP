# 规格增量：槽位账本运维可观测与 Redis Cluster 兼容

## ADDED Requirements

### Requirement: Redis Cluster 事务键同槽
系统 MUST 将同一租户的槽位、会话元数据与预热租约键放在同一 Redis hash tag
下，使 WATCH/MULTI 与多键操作可在 Redis Cluster 单槽内执行。

#### Scenario: 账本键共享同一 hash tag
- GIVEN 槽位账本以默认 Redis 后端初始化
- WHEN 检查 `slots`、`sessions`、`prewarm` 三个键名
- THEN 三键 MUST 共享同一 `{bocomadp:session-slot:<tenant>}` hash tag
- AND 单机与 Cluster 模式下键名格式一致

### Requirement: 预热租约续租、失效停止与过期恢复
系统 MUST 在预热执行期间周期续租预热租约；租约丢失时 MUST 停止剩余槽位预热
并保留其他副本接管能力；`finish_prewarm` MUST 仅在 token 仍匹配时释放租约
并返回成功。

#### Scenario: 长预热期间租约续租
- GIVEN 槽位预热耗时超过锁租约周期
- WHEN 当前副本持续预热并在租约到期前续租
- THEN 租约 MUST 保持由当前副本持有
- AND `renew_prewarm` 仅在 token 匹配时成功

#### Scenario: 租约过期后其他副本恢复预热
- GIVEN 副本 A 领取预热租约后异常退出且未释放
- WHEN 租约按 TTL 过期后副本 B 启动预热
- THEN 副本 B MUST 能重新领取租约并幂等完成全部槽位预热
- AND 副本 A 迟到的 `finish_prewarm` MUST 返回失败且不得删除副本 B 的租约

### Requirement: 终态提交返回值处理与可观测探活
系统 MUST 显式处理槽位归还/回收/重建/预热终态提交返回值；成功路径 token
失效 MUST 抛出归还错误，降级路径提交未生效 MUST 记录告警。系统 MUST 提供
账本连通性探活与操作/槽位状态指标，并在预热前校验账本可用。

#### Scenario: 启动预热前账本探活失败
- GIVEN 槽位模式启用且账本不可用
- WHEN 调用预热启动流程
- THEN `health_check` MUST 失败且预热 MUST 报错中止
- AND 不得在不健康账本上静默跳过预热

#### Scenario: 指标反映操作与槽位状态
- GIVEN 槽位池已完成 acquire、配额失败与 release
- WHEN 读取 `metrics()`
- THEN MUST 返回对应 `acquire_total/acquire_failed/release_total`
- AND MUST 返回当前 `slots_idle/slots_busy/slots_degraded` 计数
