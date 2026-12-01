# Agent 与场景配置迁移规格增量

## ADDED Requirements

### Requirement: Agent 配置真源

存量 Agent 的定义 MUST 迁移为 `agent_configs/agents.yml` 中的配置，模型候选 MUST 由 `models/*.yaml` 模型卡提供，环境开关 MUST 由 `.env` 提供。

#### Scenario: Agent 等价性验收

- **GIVEN** 一个存量 Agent 使用 `Agent(name, system_prompt, model, toolkit, state, middlewares)` 构造
- **WHEN** 迁移到目标脚手架
- **THEN** 其名称、系统提示词、模型、权限模式、工具集与中间件 MUST 在配置中一一对应
- **AND** 同一输入下最终回复与工具调用序列 MUST 与旧版一致

#### Scenario: 配置生效方式

- **GIVEN** Agent 配置、模型卡或 `.env` 被修改
- **WHEN** 文件保存
- **THEN** `agent_configs/` 与模型卡 MUST 在约 2 秒内热更生效
- **AND** `.env`、提示词、规则文件与自定义工具 MUST 明确标记为重启生效

### Requirement: 工具、技能与记忆配置迁移

企业工具 MUST 通过 `@tool` 装饰器与 `CUSTOM_TOOLS_DIR` 接入，技能 MUST 通过 `skills.yml` 与技能目录接入，记忆 MUST 通过 `MEMORY_ENABLED` 与 `agents.yml` 的 memory 块接入。

#### Scenario: 工具行为回归

- **GIVEN** 存量工具来自 `ToolRegistry.register()` 或 `build_enterprise_tools()`
- **WHEN** 迁移到目标脚手架
- **THEN** 工具名（含中文映射）、输入 schema、权限行为与调用结果 MUST 保持不变
- **AND** MCP server 声明 MUST 与目标框架配置格式一致

#### Scenario: 记忆开关灰度

- **GIVEN** 某 Agent 开启记忆能力
- **WHEN** 按用户或 Agent 灰度关闭记忆
- **THEN** 会话主流程 MUST 不受影响
- **AND** 记忆配置接口 MUST 返回当前生效状态

### Requirement: 编排模式映射

源框架的链式、团队主从、广播式、辩论交替编排 MUST 分别映射为 `PIPELINE_SEQUENTIAL`、`SUPERVISOR`、`PIPELINE_PARALLEL`、`DEBATE`；角色差异由多 Agent 配置与意图路由表达。配置 MUST 遵循后端 10 种可用、前端仅展示 7 种的实际能力边界。

#### Scenario: 四类编排 smoke 用例

- **GIVEN** 四类源编排各有一个可运行样例
- **WHEN** 在目标框架中以对应 PatternType 执行
- **THEN** 任务拆解、并行/串行调度与结果聚合行为 MUST 与源框架语义一致
- **AND** Worker 的角色提示词、权限模式与模型 MUST 由 `agents.yml` 正确解析

#### Scenario: 隐藏模式的启用条件

- **GIVEN** 前端不展示 `SUPERVISOR` 与 `GRAPH`
- **WHEN** 业务需要主从或状态图编排
- **THEN** 工程 MUST 通过业务预装配实例或降级为 `PIPELINE_PARALLEL`
- **AND** MUST NOT 假设前端面板可直接配置这两种模式

#### Scenario: 配置模式字段完整性

- **GIVEN** 使用 `CONFIG_SOURCE=database` 且 `CONFIG_SEED_FROM_FILES=true`
- **WHEN** 从文件灌库并解析意图配置
- **THEN** `agent` 键 MUST 被正确下发到运行态
- **AND** 若存在字段映射缺口，MUST 记录并采用 file 模式回退

### Requirement: RAG 与召回接入

知识检索场景 MUST 使用行内 `EmbeddingService` 与召回服务接入，不得假设 AgentScope 原生 RAG 组件在目标框架中可用。

#### Scenario: 自定义召回恢复

- **GIVEN** `custom_recall` 演示实现已从框架中删除
- **WHEN** 存量场景依赖 `ENTITY_RECALL_PROVIDER`
- **THEN** 工程 MUST 提供可用的自定义召回类并配置类路径
- **AND** 召回命中率与延迟 MUST 不低于迁移前基线
