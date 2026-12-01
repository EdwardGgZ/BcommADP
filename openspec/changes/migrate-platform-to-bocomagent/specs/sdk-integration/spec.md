# SDK 接入规格增量

## ADDED Requirements

### Requirement: 发布分支基线

平台集成工程 MUST 以 `/home/zhenggong/BocomAgentFramework` 的 `release-prd-261127` 分支（HEAD `29840ae`）为唯一 SDK 基线，分支代码的口径 MUST 优先于历史文档。

#### Scenario: 基线锁定

- **GIVEN** 仓库同时存在 main、多个 feature 分支与 release 分支
- **WHEN** 选择迁移用 SDK
- **THEN** 工程 MUST 固定 `release-prd-261127` 的 HEAD commit
- **AND** 分支已实现的 MCP 2.x 服务端改造 MUST NOT 重复实施

#### Scenario: 文档与代码冲突

- **GIVEN** 文档中 `Agent.md` 写 AgentScope 2.0.5、本地手册写 `CONFIG_SOURCE=file`
- **WHEN** 确定版本与配置模式
- **THEN** MUST 以分支 `requirements.txt`（2.0.11）与 `.env.local`（database）为准
- **AND** 冲突项 MUST 在差异说明中登记

### Requirement: SDK 制品与版本冻结

平台集成工程 MUST 以 `bocomagent` whl 加 `bocom-starter` 脚手架作为唯一运行形态，并在单一锁文件中冻结 AgentScope 版本与 whl 制品坐标。

#### Scenario: 版本一致性校验

- **GIVEN** 工程同时存在脚手架依赖、SDK 依赖与本地开发依赖声明
- **WHEN** 执行依赖安装或 CI 构建
- **THEN** 所有来源的 AgentScope 版本 MUST 一致（目标 2.0.11）
- **AND** whl 发行名/导入名 MUST 与锁文件一致，不得出现拼写冲突

#### Scenario: 未冻结版本时禁止迁移编码

- **GIVEN** 制品坐标与 AgentScope 版本尚未取得框架维护方确认
- **WHEN** 开发者准备实施阶段 1 之后的任务
- **THEN** 迁移流程 MUST 阻止编码并指向版本确认单

### Requirement: whl 扩展边界

平台集成工程 MUST NOT 修改 whl 内的 HTTP 路由、中间件、装配时序与运行态数据库表结构；新增能力 MUST 通过允许的配置目录与扩展点或框架侧需求实现。

#### Scenario: 平台特有路由的承接

- **GIVEN** 存量平台存在一个框架未提供的管理路由
- **WHEN** 迁移该路由
- **THEN** 工程 MUST 先尝试框架 `/api/*`、`/agents/invoke`、`/manage` 能力
- **AND** 若无法承接，MUST 提交框架需求，不得在业务仓库复制或改写 whl 路由

#### Scenario: 配置真源检查

- **GIVEN** 开发者需要变更 Agent、模型、工具或记忆行为
- **WHEN** 提交变更
- **THEN** 变更 MUST 落在 `agent_configs/`、`models/*.yaml`、`.env`、`src/tools/*.py` 或 `src/custom_recall/` 之一
- **AND** 不得直接修改已安装 whl 内文件

### Requirement: patch_toolkit 启动门禁

所有脱离 `app.main` 的自定义装配入口 MUST 在创建 Agent 或 Toolkit 之前调用 `patch_toolkit()`，并验证 Agent 工厂已成功注册。

#### Scenario: 自定义入口启动

- **GIVEN** 一个本地调试脚本或自定义服务入口绕过 `app.main`
- **WHEN** 入口初始化装配
- **THEN** `patch_toolkit()` MUST 先于任何 Agent 构造执行
- **AND** 启动自检 MUST 断言 `agent_factories > 0`
- **AND** 断言失败时 MUST 以非零状态退出并输出明确错误

#### Scenario: 脚手架标准入口启动

- **GIVEN** 使用 `starter/main.py` 拉起标准服务
- **WHEN** 服务启动完成
- **THEN** 启动日志 MUST 包含框架装配成功标识
- **AND** 同一个自检函数 MUST 被复用，避免标准入口与自定义入口行为漂移
