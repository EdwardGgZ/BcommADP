# 技能服务规格增量

## ADDED Requirements

### Requirement: 公私技能分层与统一服务

平台 MUST 提供统一的 `SkillService` 作为技能领域唯一入口，统一承接公共技能查询/删除、技能市场列表与内容查询、SkillHub 下载安装、用户私有技能创建/上传/查询/删除、技能绑定与解绑；平台 HTTP 路由与运行期工具 MUST 复用该服务。公共技能真源为 SDK `skill_config` + 共享技能目录；用户私有技能真源为平台按用户隔离存储，不得写入共享技能目录或 SDK `skill_config`。

#### Scenario: 市场查询与 SkillHub 下载落私有

- **GIVEN** 技能市场服务可用
- **WHEN** 调用技能列表、技能内容或安装技能
- **THEN** 结果 MUST 返回技能标识、名称与内容等契约字段
- **AND** 安装 MUST 只写入当前用户私有技能空间，不得写入 SDK `skill_config` 或共享技能目录
- **AND** 其他用户 MUST NOT 看到或绑定该技能

#### Scenario: 平台私有技能创建与上传

- **GIVEN** 当前用户提交新的技能内容或技能归档
- **WHEN** 通过上传入口或工作台创建工具保存私有技能
- **THEN** 平台 MUST 按 `user_id + skill_code` 隔离保存 SKILL.md 与配套文件
- **AND** 同名重复创建或与公共技能编码冲突 MUST 返回明确冲突错误，不得覆盖公共技能

### Requirement: 私有技能存储与隔离

平台 MUST 按用户隔离保存私有技能与私有技能绑定关系；私有技能绑定 MUST 独立存储（不损坏技能或智能体的标准配置结构）。

#### Scenario: 跨用户隔离

- **GIVEN** 用户 A 创建并绑定了私有技能
- **WHEN** 用户 B 查询、读取或试图绑定该技能
- **THEN** 用户 B 的列表与读取 MUST NOT 包含该技能
- **AND** 绑定 MUST 被拒绝

#### Scenario: 删除清理

- **GIVEN** 当前用户存在私有技能及其绑定
- **WHEN** 删除该私有技能
- **THEN** 平台 MUST 删除技能记录并清理其绑定关系

### Requirement: 技能绑定与 owner 校验

平台 MUST 支持公共技能与私有技能绑定/解绑：公共技能经 SDK manage profile 更新，私有技能写入平台绑定关系；绑定或解绑私有技能 MUST 校验当前用户同时是技能归属人与目标智能体 owner；解绑不存在的绑定 MUST 保持幂等。

#### Scenario: 工作台内创建并绑定私有技能

- **GIVEN** 用户在工作台提出创建技能需求且存在本人创建的智能体
- **WHEN** `_agent-creator` 调用技能创建工具并绑定到该智能体
- **THEN** 技能 MUST 出现在该用户私有技能空间与该智能体的绑定关系中
- **AND** 不得写入全局技能配置与共享技能目录

#### Scenario: 绑定他人智能体被拒绝

- **GIVEN** 目标智能体 owner 不是当前用户
- **WHEN** 当前用户尝试绑定自己的私有技能
- **THEN** 平台 MUST 拒绝绑定

### Requirement: 私有技能运行期注入

平台 MUST 通过 SDK 自定义中间件扩展点按会话用户与智能体把已绑定的私有技能注入系统提示词，且仅当私有技能归属会话用户且绑定到当前智能体时生效；运行期工具 MUST 能读取私有技能正文与配套文件。

#### Scenario: 本人会话注入私有技能

- **GIVEN** 用户 A 将私有技能绑定到自己的智能体且工作台启用私有技能中间件
- **WHEN** 用户 A 与该智能体对话
- **THEN** 系统提示词 MUST 包含该私有技能的 SKILL.md 指引
- **AND** 用户 A 可通过 `platform_get_skill` 获取其配套文件

#### Scenario: 其他用户对话不注入

- **GIVEN** 用户 B 与同一智能体对话
- **WHEN** 构建系统提示词
- **THEN** MUST NOT 注入用户 A 的私有技能

### Requirement: 工作台技能运行期工具

平台 MUST 为 `_agent-creator` 提供技能相关运行期工具，覆盖技能市场列表/内容/安装、私有技能创建、技能列表/详情、技能绑定/解绑；工具返回结构 MUST 与平台内部 snake_case 契约一致。平台 MUST NOT 提供把私有技能发布/上架到市场的运行期工具或 HTTP 接口。

#### Scenario: 运行期技能工具注册

- **GIVEN** 平台启动并完成运行期工具注册
- **WHEN** `_agent-creator` 加载可用工具
- **THEN** 可用工具 MUST 包含 `platform_list_skill_hub`、`platform_get_skill_hub`、`platform_install_skill`、`platform_create_skill`、`platform_list_skills`、`platform_get_skill`、`platform_bind_skill`
- **AND** MUST NOT 包含私有技能发布工具

#### Scenario: 不提供发布入口

- **GIVEN** 用户拥有私有技能
- **WHEN** 查询平台技能路由与运行期工具
- **THEN** 平台 MUST NOT 提供将其发布到公共技能库或市场的接口；市场发布属于 SkillHub 自身能力

### Requirement: 内置公共技能资产

平台 MUST 在 `runtime/agent_configs/skills/` 维护随仓库版本化的公共技能资产，至少包含 `skill-creator` 与 `knowledge-search-connector`，并随配置灌库与 `_agent-creator` 默认绑定；不得伪造无来源的内置技能文件。

#### Scenario: 内置公共技能灌库与绑定

- **GIVEN** 平台以 `CONFIG_SOURCE=database` 与文件种子启动
- **WHEN** 执行配置初始化与内置智能体对齐
- **THEN** 内置公共技能 MUST 写入 SDK `skill_config`
- **AND** `_agent-creator` 的默认公共技能列表 MUST 包含 `skill-creator` 与 `knowledge-search-connector`
