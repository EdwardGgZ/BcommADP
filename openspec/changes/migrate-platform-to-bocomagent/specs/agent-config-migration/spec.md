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

### Requirement: 编排模式与 SDK 意图真源

平台编排 MUST 以 SDK `intent_node` 与 `intent_skill_mapping` 为唯一真源，MUST NOT 新增本地编排表；平台经 `/platform/orchestrations` 做字段适配、校验与 CRUD。可配置执行的模式 MUST 限定为 `ROUTING`、`PIPELINE_SEQUENTIAL`、`PIPELINE_PARALLEL`、`PIPELINE_LOOP`、`MSGHUB`、`DEBATE`、`TODO_LIST`；`SINGLE_AGENT` 是单智能体模式而非编排；`SUPERVISOR` / `GRAPH` 依赖启动期预装配实例，平台 MUST 拒绝通过配置创建或编辑。`MSGHUB` / `DEBATE` MUST 至少 2 个参与方，`TODO_LIST` MUST 指定主控，`max_rounds` MUST 仅适用于 `MSGHUB` / `DEBATE`，参与方与主控 MUST 为已存在智能体。旧团队路由、旧团队表、`team` 模块与旧模板类型 MUST 删除且 MUST NOT 提供兼容层。

#### Scenario: 创建与更新编排

- **GIVEN** 调用方通过 `/platform/orchestrations` 提交可配置模式、参与方列表与主控
- **WHEN** 平台受理创建或更新
- **THEN** 平台 MUST 校验模式、参与方数量、主控与智能体存在性，并写入 SDK 意图与映射
- **AND** 更新 MUST 同步意图节点与 `intent_skill_mapping.agent`
- **AND** 校验不通过 MUST 返回 422，`intent_type` 冲突 MUST 返回 409

#### Scenario: 预装配模式拒绝

- **GIVEN** 请求模式为 `SUPERVISOR` 或 `GRAPH`
- **WHEN** 调用方创建或编辑编排
- **THEN** 平台 MUST 返回 422 并说明该模式依赖启动期预装配，不通过配置创建

#### Scenario: 编排删除与成员保护

- **GIVEN** 一个编排引用了若干参与方智能体
- **WHEN** 删除该编排或删除被引用智能体
- **THEN** 删除编排 MUST 只删除 SDK 意图与映射，MUST NOT 删除成员智能体
- **AND** 删除被编排引用的智能体 MUST 返回 409 并列出引用它的编排

#### Scenario: 一句话创建自动选择

- **GIVEN** 调用方通过 `create_agent_app` 提供需求、名称与成员，`pattern_type` 为 `AUTO` 或显式值
- **WHEN** 平台执行创建
- **THEN** 单成员 MUST 创建单智能体；多成员 MUST 按显式模式或确定性规则选择 7 种可执行模式之一
- **AND** 显式 `SINGLE_AGENT` 多成员、预装配模式或非法模式 MUST 被拒绝
- **AND** 每个成员 MUST 生成新 `agent_code` 并记录首版本；编排创建失败 MUST 逆序回滚本次创建的成员与意图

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
- **AND** 模板 MUST 仅支持「单个智能体（`agent`）」与「编排（`orchestration`）」两类；模板收录 MUST 仅 reviewer 可操作
- **AND** 单智能体模板 MUST 引用来源 `agent_code`；被编排引用的智能体 MUST 通过编排模板收录并返回 422 拒绝单智能体模板
- **AND** 编排模板 MUST 保存意图元数据与成员基础配置快照（不含技能、工具绑定与凭证），并记录主控来源映射
- **AND** 使用模板 MUST 复制到当前用户的无归属开发空间：单智能体创建新 `agent_code`，编排为快照成员创建新 `agent_code`、重建意图与 `sub_agent_names`/主控映射，失败 MUST 回滚已创建项；MUST NOT 复制技能、工具绑定与凭证；已下架模板 MUST 返回 404

#### Scenario: 对话式工厂与复制

- **GIVEN** 用户通过对话创建或修改智能体，或从已有智能体复制
- **WHEN** 工厂工具执行
- **THEN** MUST 使用普通 Agent + `@tool` 调用 manage API；一句话创建 MUST 支持单智能体与 7 种可执行编排模式并能自动选择
- **AND** 复制 MUST 读取源 Agent 配置并创建新 `agent_code`，MUST NOT 复制技能、工具绑定与凭证

#### Scenario: 内置智能体工厂的可见性与发布

- **GIVEN** 平台配置供给的内置智能体 `_agent-creator` 用于智能工作台的对话式创建
- **WHEN** 管理端列出智能体或对该智能体发起发布
- **THEN** `_agent-creator` MUST NOT 出现在智能体开发、个人创建与编排成员选择的列表中
- **AND** 发布接口 MUST 以 403 拒绝内置智能体，MUST NOT 写入市场或审批记录
- **AND** 按 `agent_code` 读取 profile、创建会话与调用 `create_agent_app` 工厂工具 MUST 保持可用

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

### Requirement: 配置链路单一真源

平台面向前端的配置链路 MUST 以 SDK 1.3.1 为唯一真源：身份字段统一使用 `agent_code`/`agentCode`，`config_json` 只允许 `memory/context/workspace/knowledge`，技能与工具绑定经 `/platform/agents/{agent_code}/profile` 及对应绑定门面写入。平台 MUST NOT 保留影子配置表、旧字段名或 SDK 不存在的配置块。

#### Scenario: Agent 配置写入边界

- **GIVEN** 前端提交 Agent 基础字段、配置块或技能/工具绑定
- **WHEN** 平台受理更新
- **THEN** 未知字段与未知配置块 MUST 被拒绝
- **AND** SDK camel/snake 字段 MUST 映射为平台 `agent_code` 契约，`agentId`/`agent_id` MUST NOT 出现在平台响应中
- **AND** 技能与工具 MUST 以 SDK profile 的全量覆盖语义写回并触发热更

#### Scenario: 知识库配置链路

- **GIVEN** 用户为企业 Agent 选择知识库或调整检索参数
- **WHEN** 保存配置
- **THEN** 平台 MUST 只写 `config.knowledge.space_codes` 及 SDK `KnowledgeAgentPolicy` 允许的字段
- **AND** `space_code_list`、`team_space_code_list`、`psnl_category_id_list`、`owner_user_code` 绑定链路 MUST NOT 再出现
- **AND** 平台知识库管理/文档 CRUD 继续保留，但不作为第二份 Agent 选库配置

#### Scenario: 会话与模型链路

- **GIVEN** 前端创建会话并发送消息
- **WHEN** 调用 SDK gateway 接口
- **THEN** 创建会话 MUST 只传 `title` 与 `agentCode`
- **AND** 模型与思考开关 MUST 在消息请求级以 `model`/`enableThinking` 传入
- **AND** session payload 与聊天请求 MUST NOT 含 `chat_model_config`、`credential_id`、`default001`/`default002`

### Requirement: 自定义技能包上传

平台 MUST 保留自定义技能上传能力，但只承担解析与校验；技能正文与绑定真源 MUST 落在 SDK。

#### Scenario: 上传 SKILL.md 或 zip

- **GIVEN** 用户上传 UTF-8 `SKILL.md` 或包含 `SKILL.md` 的 zip 包
- **WHEN** 平台受理上传
- **THEN** 平台 MUST 从 frontmatter `name`/`description`、zip 目录名或文件名解析 `skill_code`
- **AND** 平台 MUST 调用 SDK `POST /api/manage/skills` 写入 `skill_config.content`，由 SDK 触发热更
- **AND** 平台 MUST NOT 保存技能正文副本或恢复 AES Token、标签直写链路

#### Scenario: 上传后绑定

- **GIVEN** 自定义技能已写入 SDK `skills` 资源
- **WHEN** 用户把该技能绑定到 Agent
- **THEN** 绑定 MUST 经 SDK profile 的 `skills` 写回
- **AND** 已上传技能列表 MUST 从 SDK `/api/manage/skills` 读取
