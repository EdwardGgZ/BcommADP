# 内置排障助手与只读诊断工具规格增量

## ADDED Requirements

### Requirement: 内置排障助手注册与访问控制

平台 MUST 在启动期幂等注册受管内置智能体 `_ops-assistant`，其系统提示词、默认技能与 workspace 配置与当前平台定义对齐，且 MUST NOT 进入用户可见的智能体开发列表、市场与发布审批体系。

#### Scenario: 启动期注册排障助手

- **GIVEN** 平台以任一 `ENV` 启动且尚未存在 `_ops-assistant`
- **WHEN** 平台执行启动初始化
- **THEN** 管理态中 MUST 创建 `_ops-assistant`，其 `skills` 为空、`config.workspace` 为空、提示词包含排障职责与只读约束
- **AND** 重复启动 MUST NOT 重复创建或重复绑定

#### Scenario: 所有已登录用户可调用排障助手

- **GIVEN** 已登录用户发起 `POST /api/sessions` 或 `POST /api/sessions/{id}/messages`，目标为 `_ops-assistant`
- **WHEN** 请求带有可信身份（有效 `guwpToken` 或 `?User=` 直连入口），且为任意已登录角色
- **THEN** 请求 MUST 被放行并按内置智能体调试池处理
- **WHEN** 请求无可信身份
- **THEN** 平台 MUST 返回 403，且不转发到 SDK
- **AND** `_agent-creator` 的"任意已登录用户可调用"行为 MUST 保持不变

#### Scenario: 内置码回归

- **GIVEN** SDK 中同时存在 `_agent-creator`、`_ops-assistant` 与用户自建智能体
- **WHEN** 平台查询智能体列表、报表 KPI 或发布状态
- **THEN** 两个内置码 MUST 均被排除/按未发布内置目标处理
- **AND** 用户自建智能体的可见性与发布状态 MUST 不受影响

### Requirement: 排障前置路由（新建会话前显式分流）

平台 MUST 提供 `POST /api/assistant/route`（所有已登录用户可用），在**新建会话前**根据问题文本给出建议目标；命中排障类问题时返回 `agent_code="_ops-assistant"`，否则返回空串；平台 MUST NOT 在已有业务会话的消息里按内容改写运行目标。

#### Scenario: 命中排障类问题

- **GIVEN** 已登录用户提交问题「智能体超时了，一直转圈」
- **WHEN** 调用 `POST /api/assistant/route`
- **THEN** 响应 `matched=true`、`agent_code="_ops-assistant"` 并给出分类与命中关键词
- **AND** 调用方据此显式以 `_ops-assistant` 创建会话，由入口守卫写入 `session_targets` 并计算池归属

#### Scenario: 未命中或创建需求

- **GIVEN** 用户提交「今天天气怎么样」或「帮我创建一个处理超时提醒的智能体」
- **WHEN** 调用 `POST /api/assistant/route`
- **THEN** 响应 `matched=false`、`agent_code=""`，不引导到排障助手
- **AND** 若同时包含明确排障意图（排查/报错/用不了等），即便含创建词仍可命中
- **AND** 空问题或超长问题 MUST 被校验拒绝（422）

#### Scenario: 不破坏已有会话绑定

- **GIVEN** 用户已在与业务智能体 A 的会话中对话
- **WHEN** 用户在该会话发送包含「超时」等关键词的消息
- **THEN** 平台 MUST NOT 改写该会话的运行目标，仍按既有 `session_targets` 与 `agent` 执行
- **AND** 排障分流只发生在新建会话前

### Requirement: 排障助手只读诊断工具

平台 MUST 通过运行期工具注册扩展点为 `_ops-assistant` 注入只读诊断工具，工具 MUST 经平台适配层访问智能体配置、告警指标、运行态与会话消息，且 MUST NOT 修改任何平台或智能体配置；工具 MUST 按调用人角色裁剪返回数据。

#### Scenario: 工具绑定与角色裁剪

- **GIVEN** 平台完成启动期运行期工具注册
- **WHEN** 检查工具绑定
- **THEN** 排障工具 MUST 仅绑定到 `_ops-assistant`
- **AND** 工具实现 MUST NOT 直接 import `bocomagent`
- **AND** 匿名调用任一排障工具 MUST 返回 `success=false`

#### Scenario: 普通用户仅可见本人或已发布智能体

- **GIVEN** 普通用户调用排障工具
- **WHEN** 查询智能体列表/配置/告警/运行态
- **THEN** 列表 MUST 只包含本人创建或已发布市场的智能体
- **AND** 本人创建智能体 MUST 返回脱敏配置；他人已发布智能体 MUST 仅返回公开摘要；他人未发布智能体 MUST 拒绝
- **AND** 告警与指标 MUST 仅包含可见智能体相关数据，且 MUST NOT 包含平台全局指标
- **AND** 运行态 MUST 要求指定可见的 `agent_code`，且 MUST NOT 返回全局限额、全局槽位明细或 Redis 细节

#### Scenario: 审核员/管理员可查看全局

- **GIVEN** 审核员或管理员调用排障工具
- **WHEN** 查询列表/配置/告警/运行态
- **THEN** 工具 MUST 返回全量视角（含全局告警、并发限额、槽位占用与平台可用性）

#### Scenario: 排查智能体超时

- **GIVEN** 用户描述某智能体超时，并给出或由工具定位 `agent_code`
- **WHEN** 助手依次调用配置、告警指标、运行态与会话错误工具
- **THEN** 工具 MUST 返回该智能体的模型/场景码/工具/发布态（按权限裁剪）、首 token 延迟与并发相关指标、并发与槽位占用、近期会话失败或空白回复摘要
- **AND** 当任一数据源不可用时 MUST 返回局部错误或"未采集到数据"说明，不使工具整体崩溃
- **AND** 工具结果 MUST 对超长文本做截断与脱敏，且不返回系统提示词全文与凭证

#### Scenario: 会话错误查询遵循 SDK 归属

- **GIVEN** 用户查询指定 `session_id` 的消息
- **WHEN** 工具以当前登录用户身份向 SDK 读取消息
- **THEN** 若会话归属当前用户 MUST 返回错误/失败摘要
- **AND** 若 SDK 拒绝访问 MUST 返回可读错误与后续建议，不绕过 SDK 归属校验
