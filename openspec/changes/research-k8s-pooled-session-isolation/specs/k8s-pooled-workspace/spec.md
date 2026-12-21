# K8s 池化会话隔离 规格增量（研究原型）

## ADDED Requirements

### Requirement: 常驻 Pod 池与会话独占

系统 MUST 在 K8s 上以固定数量的常驻 Pod 作为执行槽位，Pod 不随单个会话创建或销毁；每个 Pod 在同一时刻 MUST 只服务于一个会话。

#### Scenario: 会话占用独立槽位

- **GIVEN** 池中有 N 个常驻 Pod，Redis 槽位账本全部为空闲
- **WHEN** 两个不同会话各申请一个执行槽位
- **THEN** 系统 MUST 将两个会话分配到两个不同 Pod
- **AND** 每个 Pod 的账本状态 MUST 标记为被对应会话占用

#### Scenario: 槽位耗尽时拒绝或排队

- **GIVEN** 所有 N 个 Pod 均被会话占用
- **WHEN** 第 N+1 个会话申请执行槽位
- **THEN** 系统 MUST 拒绝该申请或将其放入有界等待队列
- **AND** 队列满或超时 MUST 返回明确的限流响应，不得强行复用已占用 Pod

### Requirement: 会话级工作区隔离

系统 MUST 为每个会话提供独立工作目录，跨会话文件不得互相可见；工作目录 MUST 位于对应 Pod 的私有存储中，不跨 Pod 共享。

#### Scenario: 两会话工作区不串

- **GIVEN** 会话 A、B 分别占用不同槽位
- **WHEN** 会话 A 在其工作目录写入文件
- **THEN** 会话 B MUST 无法在其工作目录看到 A 的文件

#### Scenario: 换会话清空工作区

- **GIVEN** 某槽位刚归还、其工作区残留上一会话文件
- **WHEN** 系统把该槽位分配给新会话
- **THEN** 系统 MUST 在激活新会话前清空上一会话工作目录
- **AND** 若清空或归档失败 MUST 将该槽位标记为不可用并重建，不得直接复用

### Requirement: 会话恢复

系统 MUST 在会话停用时将工作区归档到对象存储，并在再次激活同一会话时恢复，使会话内容不因槽位变化而丢失。

#### Scenario: 停用后跨槽位恢复

- **GIVEN** 会话 A 曾在槽位 1 工作并已归档
- **WHEN** 会话 A 再次申请并在槽位 2 激活
- **THEN** 系统 MUST 从对象存储恢复会话 A 的工作区内容
- **AND** 恢复后会话 A 的工作区 MUST 与归档时一致

### Requirement: 同用户会话粘滞复用
系统 MUST 在粘滞窗口内把同一用户的多个会话集中到同一执行槽位，且 MUST NOT 在窗口内为同用户新会话重复执行归档/恢复往返；窗口过期、会话关闭或新会话属于其他用户时 MUST 走归还流程清空槽位后再分配。

#### Scenario: 窗口内同用户会话复用同槽位
- GIVEN 用户 alice 的会话 A 占用槽位 1 且处于粘滞窗口内
- WHEN alice 新建会话 B
- THEN 系统 MUST 把会话 B 分配到槽位 1
- AND MUST NOT 对会话 A 执行 stage-out 归档

#### Scenario: 跨用户切换先清空再分配
- GIVEN 槽位 1 被用户 alice 占用、工作区残留会话文件
- WHEN 用户 bob 申请执行槽位
- THEN 系统 MUST 先完成 alice 会话归档、进程停止、工作目录清空、账本回 IDLE
- AND 仅在上述步骤全部成功后才把槽位 1 分配给 bob
- AND 任一清空步骤失败 MUST 将槽位标为 DEGRADED 并重建，不得直接复用

### Requirement: 会话数据与产物外置对象存储
系统 MUST 把会话工作区与产物以会话为键存入可替换的对象存储后端，容器私有工作区仅为运行时缓存；切换用户时 MUST 只恢复目标会话的文件，且 MUST NOT 恢复其他会话或 agent 级共享资产（skills/.mcp）。

#### Scenario: 按会话键恢复指定文件
- GIVEN 对象存储中存在会话 A 与会话 B 的归档
- WHEN 会话 A 在任一槽位激活
- THEN 系统 MUST 仅恢复会话 A 键下的工作区与产物
- AND MUST NOT 恢复会话 B 的文件

#### Scenario: 技能与 MCP 不随会话归档
- GIVEN agent 的 skills/.mcp 为跨会话共享资产
- WHEN 任意会话执行 stage-out 或槽位归还清空
- THEN 系统 MUST NOT 删除或清空 agent 级 skills/.mcp
- AND 交付后 skills/.mcp MUST 仍对所有会话可用

#### Scenario: 对象存储后端可替换
- GIVEN 当前生产使用 MinIO（S3 兼容），后续迁移行内 OSS
- WHEN 系统执行会话归档/恢复
- THEN 系统 MUST 通过统一存储端口调用，不得在会话生命周期代码中硬编码单一对象存储 SDK
- AND 切换后端 MUST 仅替换存储端口实现与配置，不改会话粘滞/归还/清空逻辑

### Requirement: 多副本共享账本

槽位占用状态 MUST 由集中式账本（Redis）维护，平台多副本 MUST 看到一致的槽位状态，不得各自维护本地槽位表。

#### Scenario: 多副本不重复占用

- **GIVEN** 平台存在两个服务副本，共享同一 Redis 账本
- **WHEN** 两个副本同时为会话申请空闲槽位
- **THEN** 系统 MUST 保证同一 Pod 只被其中一个会话占用
- **AND** 任一副本 MUST 能看到另一副本产生的占用状态

### Requirement: 研究结论交付

本期 MUST 产出可评审的设计与原型验证结果，并给出是否替换现有 SharedPvc 方案的明确建议；MUST NOT 修改生产沙箱实现或 SDK whl。

#### Scenario: 原型验证与结论

- **GIVEN** 本地 K8s 集群可用
- **WHEN** 原型完成槽位分配、隔离、恢复、准入四项验证
- **THEN** 系统 MUST 记录每项验证结果
- **AND** MUST 给出保留/替换/并存三选一建议及工作量与风险说明
