# 智能体 owner 隔离规格增量

## ADDED Requirements

### Requirement: 平台智能体列表与编辑按 owner 隔离

平台 MUST 以智能体 `created_by` 作为 owner 归属：列表 MUST 仅返回当前操作人的智能体（审批人 reviewer 例外可查看全量），详情、profile、技能/工具绑定、更新、复制来源与删除 MUST 要求当前操作人是 owner 或审批人（reviewer）角色，否则拒绝；对话入口保持开放，不做 owner 限制。

#### Scenario: 普通用户列表只见自己的智能体

- **GIVEN** 存在用户 A 与用户 B 创建的智能体
- **WHEN** 用户 A 请求平台智能体列表
- **THEN** 结果 MUST 只包含用户 A 创建的智能体

#### Scenario: 非 owner 编辑被拒绝

- **GIVEN** 智能体属于用户 B
- **WHEN** 用户 A 请求详情、更新或绑定技能
- **THEN** 平台 MUST 返回拒绝（403）

#### Scenario: 审批人例外

- **GIVEN** 操作人为 reviewer 角色
- **WHEN** 请求智能体列表或更新他人智能体
- **THEN** 平台 MUST 允许管理操作

#### Scenario: 对话开放

- **GIVEN** 会话用户不是目标智能体 owner
- **WHEN** 发起与该智能体的对话
- **THEN** 平台 MUST NOT 因 owner 不同而拒绝对话

### Requirement: 运行期工具使用会话身份与平台私有绑定清理

运行期智能体管理工具 MUST 从会话上下文读取当前用户身份执行 owner 校验，缺失身份时 MUST 返回明确错误；删除智能体或创建失败回滚时 MUST 清理该智能体的平台私有技能绑定。

#### Scenario: 运行期工具按会话用户过滤

- **GIVEN** 会话用户为 A 且存在 A、B 两个用户的智能体
- **WHEN** `_agent-creator` 调用 `platform_list_agents`
- **THEN** 结果 MUST 仅包含用户 A 的智能体

#### Scenario: 跨用户更新被拒绝

- **GIVEN** 会话用户 A 不是目标智能体 owner
- **WHEN** 调用 `platform_update_agent` 或 `platform_set_agent_tools`
- **THEN** 工具 MUST 返回失败并说明无权操作

#### Scenario: 删除清理平台绑定

- **GIVEN** 智能体存在平台私有技能绑定
- **WHEN** 智能体被删除或创建回滚
- **THEN** 平台 MUST 清理对应绑定记录


### Requirement: 平台报表、编排与产品资源按 owner 隔离

平台 MUST 在所有用户可见的平台资源接口执行 owner 隔离：普通用户列表/报表只返回本人数据，详情/更新/删除/绑定 MUST 要求 owner 或审批人（reviewer）角色，否则返回拒绝（403）；审批人可查看全量。身份 MUST 还原前端 `encodeURIComponent` 编码的请求头值。范围包括监控总览与趋势、用量统计、编排配置、知识库及文档、定时任务、凭证与 Agent 凭证绑定、操作日志、上传记录及下载、平台 MCP 后端。

#### Scenario: 普通用户数据报表只含本人数据

- **GIVEN** 用户 A 与用户 B 分别创建智能体并产生会话/用量记录
- **WHEN** 用户 A 请求监控总览、趋势或用量统计
- **THEN** 结果 MUST 仅统计用户 A 的智能体、会话与记录，且不包含用户 B 的智能体计数

#### Scenario: 审批人查看全量报表

- **GIVEN** 操作人为 reviewer 角色
- **WHEN** 请求监控总览、趋势或用量统计
- **THEN** 平台 MUST 返回全量数据

#### Scenario: 编排按创建者隔离

- **GIVEN** 用户 A 与用户 B 各自创建了编排配置
- **WHEN** 用户 A 请求编排列表
- **THEN** 列表 MUST 只包含用户 A 创建的编排；用户 A 读取、更新或删除用户 B 的编排 MUST 被拒绝（403）

#### Scenario: 平台资源跨用户访问被拒绝

- **GIVEN** 知识库、定时任务、凭证、上传记录或平台 MCP 属于用户 B
- **WHEN** 用户 A 请求列表、详情、更新、删除或下载
- **THEN** 列表 MUST 不包含用户 B 的资源，写操作与下载 MUST 返回拒绝（403）

#### Scenario: Agent 绑定凭证校验 owner

- **GIVEN** 智能体或凭证属于其他用户
- **WHEN** 用户 A 尝试查询或绑定该智能体/凭证
- **THEN** 平台 MUST 返回拒绝（403）

#### Scenario: 编码身份头统一还原

- **GIVEN** 老前端按 `encodeURIComponent` 发送 `X-User-ID`
- **WHEN** 平台解析当前用户
- **THEN** 平台 MUST 以解码后的用户标识进行 owner 判断与资源归属记录
