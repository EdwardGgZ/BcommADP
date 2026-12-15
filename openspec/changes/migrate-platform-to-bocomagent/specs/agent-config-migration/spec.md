# Agent 与场景配置迁移规格增量

## ADDED Requirements

### Requirement: Agent 配置真源

存量 Agent 的定义 MUST 迁移为 SDK 配置目录中的配置，模型候选 MUST 由 `models/*.yaml` 模型卡提供，环境开关 MUST 由 `.env.*` 提供；配置写入 MUST 经平台配置挂载层生成，不得手工散改。

#### Scenario: Agent 等价性验收

- **GIVEN** 一个存量 Agent 使用 `Agent(name, system_prompt, model, toolkit, state, middlewares)` 构造
- **WHEN** 迁移到 SDK 配置基线
- **THEN** 其名称、系统提示词、模型、权限模式、工具集与中间件 MUST 在挂载产物中一一对应
- **AND** 同一输入下最终回复与工具调用序列 MUST 与旧版一致

#### Scenario: 配置挂载产物

- **GIVEN** 存量 Agent JSON 导出或平台管理端配置变更
- **WHEN** 执行 `ConfigMountPlan` 渲染与安装
- **THEN** MUST 生成 `agents.yml`、`skills.yml`、`middlewares.yml`、`remote_expose.yml` 与 `.env.bocomadp`
- **AND** 重复执行 MUST 幂等，不产生漂移字段

#### Scenario: 配置生效方式

- **GIVEN** Agent 配置或模型卡在 database 模式下经 manage API 变更
- **WHEN** 配置保存
- **THEN** 生效 MUST 依赖 manage 的 `reload_scope` 与 Redis 版本广播
- **AND** `.env`、提示词、规则文件与自定义 `.py` 工具 MUST 明确标记为重启生效，平台 MUST NOT 依赖 file 模式 FileWatch

### Requirement: 工具、技能与记忆配置迁移

企业工具 MUST 通过 `@tool` 装饰器与 `CUSTOM_TOOLS_DIR` 接入，技能 MUST 通过 `skills.yml` 与 manage 绑定接入，记忆 MUST 通过 `MEMORY_ENABLED` 与 `agents.yml` 的 memory 块接入。

#### Scenario: 工具行为回归

- **GIVEN** 存量工具来自 `ToolRegistry.register()` 或 `build_enterprise_tools()`
- **WHEN** 迁移到 SDK 配置基线
- **THEN** 工具名（含中文映射）、输入 schema、权限行为与调用结果 MUST 保持不变
- **AND** `local_tools` MUST 默认可用，`tool_permission` MUST 只约束 MCP 工具、企业工具与高风险工具
- **AND** 中文名映射 MUST 走 `tool_name_mapping.json`

#### Scenario: 技能安装与解绑

- **GIVEN** 技能包来自 SkillHub
- **WHEN** 按 Agent 安装或卸载技能
- **THEN** SkillHub MUST 仅作为下载来源，平台 MUST 解包后调用 manage 写 `skills` / `agent-skills` 触发热更
- **AND** MUST NOT 调用 `/skill/.../download` 的 database 写库分支，MUST NOT 暴露全局删除路由

#### Scenario: 记忆开关边界

- **GIVEN** 某 Agent 开启记忆能力
- **WHEN** 关闭记忆
- **THEN** 平台 MUST 只提供 Agent 级开关
- **AND** 用户级记忆灰度本期 MUST NOT 实现，会话主流程 MUST 不受记忆开关影响

### Requirement: 编排模式映射

存量 workflow / free_handoff / 专家团编排 MUST 翻译为 SDK 的 `PatternType` 实例，SDK 作为执行底座，不强求业务语义 SDK 化。映射规则 MUST 为：线性 workflow → `PIPELINE_SEQUENTIAL`，有分支 → `GRAPH`，广播 → `PIPELINE_PARALLEL` 或 `MSGHUB`，free_handoff / 专家团有主控 → `SUPERVISOR`，否则 `MSGHUB`。debate 本期 MUST NOT 实现。

#### Scenario: 存量编排映射

- **GIVEN** 存量配置含 `handoff_relations` 与 workflow target
- **WHEN** 平台启动或配置变更
- **THEN** `OrchestrationService` MUST 先校验 target 合法性，再按映射规则产出 `pattern_type`、`nodes`、`edges` 与 `sequence`
- **AND** 非法 target MUST 被拒绝并给出明确错误

#### Scenario: 隐藏模式的启用条件

- **GIVEN** SDK 调试前端只展示部分 PatternType，但 `SUPERVISOR` 与 `GRAPH` 后端可用
- **WHEN** 业务需要主从或状态图编排
- **THEN** 平台自有前端 MUST 可展示这两种模式，MUST NOT 因调试 UI 隐藏而降级
- **AND** 后端 MUST 预装配主控或图，MUST NOT 依赖前端直接配置出未装配实例

#### Scenario: 自由交接保留

- **GIVEN** 存量 `Team*` / `Task*` / `AgentInvite` 自由交接配置
- **WHEN** 迁移到 SDK 基线
- **THEN** 这些配置 MUST 保留为业务工具层，MUST NOT 强改写成 SDK pattern
- **AND** 新增场景 MUST 优先使用 SDK 原生 PatternType

### Requirement: 显式调用与意图路由

平台 MUST 保留按智能体标识直接调用的模式，并在网关层完成字段映射。

#### Scenario: 显式调用

- **GIVEN** 场景前端在请求中显式传平台 `agent_code`
- **WHEN** 请求进入 SDK
- **THEN** 网关适配层 MUST 转成 SDK 请求体 `agent`，值为对应的 `agent_code`
- **AND** `agent` 字段 MUST 跳过意图识别

#### Scenario: database 模式字段下发

- **GIVEN** `CONFIG_SOURCE=database` 且 `CONFIG_SEED_FROM_FILES=true`
- **WHEN** 从文件灌库并解析意图配置
- **THEN** `agent` 字段 MUST 被正确下发到运行态
- **AND** MUST NOT 再以历史 `_convert_mng_configs` 缺口为由回退 file 模式

### Requirement: RAG 与召回接入

知识检索场景 MUST 使用 `ENTITY_RECALL_PROVIDER` 类路径插件与本地 FAQ Mock 接入，不得假设 AgentScope 原生 RAG 组件在目标框架中可用。

#### Scenario: 自定义召回恢复

- **GIVEN** 存量场景依赖 `ENTITY_RECALL_PROVIDER`
- **WHEN** 迁移到 SDK 基线
- **THEN** 工程 MUST 提供可用的自定义召回类并配置类路径
- **AND** 召回命中率与延迟 MUST 不低于迁移前基线

#### Scenario: FAQ 短路

- **GIVEN** 行内 FAQ 服务不可达
- **WHEN** 命中 FAQ 场景
- **THEN** `mock_faq` MUST 可短路返回，保证召回场景可独立验收
- **AND** MUST 区分外部 FAQ 地址可达、本地 mock 短路、服务不可用降级三种模式

### Requirement: Agent 产品化扩展

平台 MUST 保留原平台的 Agent 模板、市场、发布审批、对话式工厂与复制能力，SDK 未提供的部分由业务侧自建表与 manage CRUD 承接。

#### Scenario: 模板与市场

- **GIVEN** 平台需要模板分类、启停、市场发布审批与标签
- **WHEN** 管理端操作模板或市场条目
- **THEN** 元数据 MUST 存业务侧自建表，Agent 本体 MUST 经 `/api/manage/*` 创建
- **AND** MUST NOT 依赖 SDK 调试管理台的产品化能力
- **AND** 模板 MUST 支持单个智能体、专家团、多智能体组合三种类型；模板收录 MUST 仅 reviewer 可操作
- **AND** 使用模板 MUST 整组复制到当前用户的无归属开发空间，专家团复制成员与团队关系，MUST NOT 复制技能、工具绑定与凭证

#### Scenario: 对话式工厂与复制

- **GIVEN** 用户通过对话创建或修改智能体，或从已有智能体复制
- **WHEN** 工厂工具执行
- **THEN** MUST 使用普通 Agent + `@tool` 调用 manage API
- **AND** 复制 MUST 基于 SDK `/agents/export`、`/agents/import` 封装产品化语义

### Requirement: 知识库与模型配置

平台 MUST 提供知识库管理与文档召回闭环，并保证模型配置与实际可用模型卡一致。

#### Scenario: 知识库管理

- **GIVEN** 原平台存在知识库列表、文档上传与图片处理
- **WHEN** 迁移到 SDK 基线
- **THEN** 平台 MUST 提供 `/knowledge_bases/*` 管理契约与文档上传端点，含 `/documents/by-url` 图片 URL 上传
- **AND** 文档召回 MUST 与 FAQ 短路共用召回基线

#### Scenario: 模型配置一致性

- **GIVEN** `.env` 的 `ELLM_MODEL` 指向某模型卡
- **WHEN** 服务启动
- **THEN** 平台 MUST 校验该模型卡 `status` 为 active
- **AND** 指向 inactive 卡时 MUST 启动失败并给出明确错误

#### Scenario: 会话标题生成器

- **GIVEN** 配置 `SESSION_TITLE_PROVIDER_FILE` 指向自定义标题插件
- **WHEN** 生成会话标题
- **THEN** MUST 使用插件生成标题
- **AND** 超时 MUST 降级到框架默认生成器并留下可观测记录

### Requirement: 场景配置边界

场景前端 MUST NOT 直接读写 Agent 配置；Agent 配置固定在 SDK 配置真源，场景业务配置由场景后端持有。

#### Scenario: Agent 配置固定

- **GIVEN** 深度研究场景接入平台
- **WHEN** 前端发起问答或任务
- **THEN** 前端 MUST 只传平台固定 `agent_code`
- **AND** Agent 的 systemPrompt / skills / tools / memory MUST 由 `agents.yml`、`skills.yml` 等 SDK 配置真源管理

#### Scenario: 场景业务配置归属

- **GIVEN** 前端存在场景、成果模板、数据源、研究深度等业务枚举
- **WHEN** 接入平台
- **THEN** 这些配置 MUST 由场景后端持有并通过业务接口下发
- **AND** 前端 `src/data.js` 的演示数据 MUST NOT 继续作为业务数据来源
