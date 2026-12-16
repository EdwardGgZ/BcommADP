# 内置智能体与运行期工具规格增量

## ADDED Requirements

### Requirement: 受管内置智能体幂等对齐

平台启动期 MUST 对受管内置智能体（如 `_agent-creator`）按最新内置定义执行幂等对齐，使其系统提示词、默认公共技能绑定与 workspace 配置与当前平台版本一致，且 MUST NOT 覆盖用户自建智能体的配置。

#### Scenario: 已有内置记录对齐

- **GIVEN** 管理态中已存在旧版本 `_agent-creator` 记录，缺少最新系统提示词、技能或 workspace 配置
- **WHEN** 平台执行启动初始化
- **THEN** 该内置智能体的 `system_prompt`、默认公共技能绑定与 `config_json.workspace` MUST 被对齐为最新内置定义
- **AND** 对齐 MUST 可重复执行且结果一致，不产生重复智能体或重复绑定

#### Scenario: 自建智能体不受影响

- **GIVEN** 存在用户自建智能体记录
- **WHEN** 平台执行启动初始化或内置对齐
- **THEN** 用户自建智能体的提示词、技能与工具配置 MUST 保持不变

#### Scenario: 工作台方法内置于提示词

- **GIVEN** 平台完成内置智能体对齐
- **WHEN** `_agent-creator` 加载系统提示词
- **THEN** 提示词 MUST 覆盖应用创建、私有/公共技能边界、文档处理与数据分析方法、知识/联网检索与深度研究报告输出要求
- **AND** 提示词 MUST 说明私有技能不会写入公共技能库且本平台不提供发布到市场的入口

### Requirement: 平台运行期工具注入

平台 MUST 通过 SDK 运行期工具注册扩展点为 `_agent-creator` 注入工作台所需平台工具（技能市场与私有技能管理、知识检索、联网检索、应用创建与智能体管理），工具注册 MUST 经平台端口适配且不直接依赖 SDK 内部实现，工具以 `agent_code` 绑定。

#### Scenario: 运行期工具绑给内置智能体

- **GIVEN** 平台启动并完成运行期工具注册
- **WHEN** `_agent-creator` 发起模型调用
- **THEN** 其可用工具 MUST 包含平台注入的技能、检索、应用创建与智能体管理工具
- **AND** 重复启动 MUST NOT 重复注册同名工具或导致绑定重复

#### Scenario: 业务层不直连 SDK

- **GIVEN** 平台源码
- **WHEN** 检查业务模块导入
- **THEN** 除适配层与运行入口外，业务代码 MUST NOT 直接 import `bocomagent`
