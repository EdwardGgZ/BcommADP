# 规格增量：跨服务配置迁移

## ADDED Requirements

### Requirement: 测试服务导出智能体配置包
系统 MUST 允许智能体 owner（或 reviewer/admin）导出包含 SDK 配置与平台信息的配置包。

#### Scenario: 导出含平台信息的配置包
- GIVEN 智能体 `demo` 由 alice 创建并开发完成
- WHEN alice 导出该智能体配置
- THEN 导出包含 SDK 原生配置（agent_config + skills/tools 绑定）
- AND 含平台侧发布档案与并发配置

#### Scenario: 非 owner 不能导出
- GIVEN 用户 bob 非 `demo` 的 owner 且非 reviewer/admin
- WHEN bob 尝试导出 `demo`
- THEN 请求返回 403

### Requirement: 生产服务一键导入但不自动上架
系统 MUST 仅允许 reviewer（含 admin）导入配置包；导入后 SDK 配置落库并热更，平台侧目标落为待发布草稿态，不得直接上架。

#### Scenario: 审核员导入配置包
- GIVEN 审核员 admin 在生产服务导入一个配置包
- WHEN 导入成功
- THEN SDK 智能体配置落库并触发热更
- AND 平台侧市场状态为 reviewing、发布审批为 pending
- AND 智能体不在市场默认列表、未进入 published

#### Scenario: 非审核员不能导入
- GIVEN 用户 alice 仅有开发者能力（无 reviewer/admin）
- WHEN alice 尝试导入配置包
- THEN 请求返回 403

#### Scenario: 非法配置包整包拒绝
- GIVEN 配置包格式版本不对或缺少必填字段
- WHEN 审核员导入
- THEN 请求返回 400，SDK 配置一条都不落库

### Requirement: 导入后经审批上架并应用并发
系统 MUST 在导入产生待发布目标后，由审核员通过既有发布审批批准才上架；批准时应用包内并发配置。

#### Scenario: 批准后上架并生效并发
- GIVEN 导入产生的 pending 发布审批，包内并发配置 max_running=3
- WHEN 审核员批准该审批
- THEN 智能体进入 published、市场可见
- AND 平台并发配置按包内值落库（max_running=3）

#### Scenario: 未批准时并发不生效
- GIVEN 导入完成但审批仍 pending
- WHEN 检查并发配置与列表
- THEN 智能体未进入业务池，包内并发配置未生效

### Requirement: 容量超限触发物理扩容而非自动扩容
系统 MUST 保持导入/上架不直接改变容器池总容量；当并发超过已配置上限时拒绝或排队，物理扩容由运维另行处理。

#### Scenario: 导入不自动扩容
- GIVEN 生产服务容器池已接近总容量
- WHEN 审核员导入并上架一个新智能体
- THEN 系统不自动增加容器池总量
- AND 新智能体按配置的 max_running/max_active_pods 运行，超限走既有并发拒绝
