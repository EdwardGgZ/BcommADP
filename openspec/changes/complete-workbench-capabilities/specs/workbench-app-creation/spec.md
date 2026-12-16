# 工作台应用创建规格增量

## ADDED Requirements

### Requirement: 应用创建支持成员技能、工具白名单与 workspace

平台 `create_agent_app` 运行期工具 MUST 支持为新建智能体或编排成员声明技能白名单、工具白名单与 workspace 开关，并 MUST 以当前会话用户作为操作人记录成员归属；公共技能白名单经 SDK manage profile 写入，当前用户私有技能白名单写入平台私有绑定关系；任一步骤失败 MUST 回滚已创建资源与平台绑定。

#### Scenario: 创建带技能与工具白名单的应用

- **GIVEN** `_agent-creator` 绑定 `create_agent_app` 工具且技能/工具配置存在
- **WHEN** 调用 `create_agent_app` 传入成员技能与工具白名单
- **THEN** 新建智能体的 manage 配置 MUST 包含对应公共技能与工具绑定
- **AND** 成员私有技能 MUST 记录为平台私有绑定
- **AND** 新建智能体的 `created_by` MUST 为当前会话用户

#### Scenario: 创建失败回滚

- **GIVEN** 成员创建、profile 写入或私有技能绑定任一步骤失败
- **WHEN** 执行 `create_agent_app`
- **THEN** 已创建的成员智能体与平台私有技能绑定 MUST 被回滚清理，不留下半创建配置

#### Scenario: 成员 workspace 开关

- **GIVEN** 新建应用成员声明 workspace 开关
- **WHEN** 完成创建
- **THEN** 成员配置的 `config_json.workspace` MUST 按声明写入
- **AND** 未声明时 MUST 使用平台默认配置（默认遵循 `WORKSPACE_BACKEND` / `WORKSPACE_ISOLATION`）

### Requirement: 工作台应用管理运行期工具

平台 MUST 为 `_agent-creator` 提供应用管理运行期工具，至少覆盖智能体列表查询、单个智能体详情、智能体更新、可用工具查询与工具设置，均以 `agent_code` 标识智能体，并 MUST 以当前会话用户身份执行 owner 校验。

#### Scenario: 查询与更新智能体

- **GIVEN** 当前会话用户存在若干自己的智能体
- **WHEN** `_agent-creator` 调用列表/详情工具并更新目标智能体
- **THEN** 列表与查询结果 MUST 仅包含当前用户拥有的智能体，并以 `agent_code` 标识且返回统一 snake_case 结构
- **AND** 更新结果 MUST 经 manage profile 生效且可被详情查询验证；技能更新中的私有技能 MUST 写入平台绑定

#### Scenario: 工具查询与设置

- **GIVEN** 目标智能体 `agent_code` 属于当前用户
- **WHEN** 调用工具查询与工具设置工具
- **THEN** 查询 MUST 返回该智能体当前可用工具与可选工具
- **AND** 设置 MUST 更新该智能体的工具绑定列表
