# 内置排障助手与只读诊断工具规格增量

## ADDED Requirements

### Requirement: 内置排障助手注册与访问控制

平台 MUST 在启动期幂等注册受管内置智能体 `_ops-assistant`，其系统提示词、默认技能与 workspace 配置与当前平台定义对齐，且 MUST NOT 进入用户可见的智能体开发列表、市场与发布审批体系。

#### Scenario: 启动期注册排障助手

- **GIVEN** 平台以任一 `ENV` 启动且尚未存在 `_ops-assistant`
- **WHEN** 平台执行启动初始化
- **THEN** 管理态中 MUST 创建 `_ops-assistant`，其 `skills` 为空、`config.workspace` 为空、提示词包含排障职责与只读约束
- **AND** 重复启动 MUST NOT 重复创建或重复绑定

#### Scenario: 仅审核员/管理员可调用排障助手

- **GIVEN** 已登录用户发起 `POST /api/sessions` 或 `POST /api/sessions/{id}/messages`，目标为 `_ops-assistant`
- **WHEN** 该用户具有审核员或管理员角色
- **THEN** 请求 MUST 被放行并按内置智能体调试池处理
- **WHEN** 该用户为普通用户
- **THEN** 平台 MUST 返回 403，且不转发到 SDK
- **AND** `_agent-creator` 的"任意已登录用户可调用"行为 MUST 保持不变

#### Scenario: 内置码回归

- **GIVEN** SDK 中同时存在 `_agent-creator`、`_ops-assistant` 与用户自建智能体
- **WHEN** 平台查询智能体列表、报表 KPI 或发布状态
- **THEN** 两个内置码 MUST 均被排除/按未发布内置目标处理
- **AND** 用户自建智能体的可见性与发布状态 MUST 不受影响

### Requirement: 排障助手只读诊断工具

平台 MUST 通过运行期工具注册扩展点为 `_ops-assistant` 注入只读诊断工具，工具 MUST 经平台适配层访问智能体配置、告警指标、运行态与会话消息，且 MUST NOT 修改任何平台或智能体配置。

#### Scenario: 工具绑定与权限

- **GIVEN** 平台完成启动期运行期工具注册
- **WHEN** 检查工具绑定
- **THEN** 排障工具 MUST 仅绑定到 `_ops-assistant`
- **AND** 非审核员/管理员调用任一排障工具 MUST 返回 `success=false` 的权限错误
- **AND** 工具实现 MUST NOT 直接 import `bocomagent`

#### Scenario: 排查智能体超时

- **GIVEN** 审核员描述某智能体超时，并给出或由工具定位 `agent_code`
- **WHEN** 助手依次调用配置、告警指标、运行态与会话错误工具
- **THEN** 工具 MUST 返回该智能体的模型/场景码/工具/发布态、首 token 延迟与并发相关指标、并发与槽位占用、近期会话失败或空白回复摘要
- **AND** 当任一数据源不可用时 MUST 返回局部错误或"未采集到数据"说明，不使工具整体崩溃
- **AND** 工具结果 MUST 对超长文本做截断，且不返回系统提示词全文与凭证

#### Scenario: 会话错误查询遵循 SDK 归属

- **GIVEN** 审核员查询指定 `session_id` 的消息
- **WHEN** 工具以当前登录用户身份向 SDK 读取消息
- **THEN** 若会话归属当前用户 MUST 返回错误/失败摘要
- **AND** 若 SDK 拒绝访问 MUST 返回可读错误与后续建议，不绕过 SDK 归属校验
