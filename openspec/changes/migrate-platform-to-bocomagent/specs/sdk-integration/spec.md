# SDK 接入规格增量

## ADDED Requirements

### Requirement: SDK whl 基线

平台集成工程 MUST 通过 whl 制品消费 SDK，不得把 SDK 源码复制进本仓库作为运行形态。SDK 版本 MUST 固定基线 `bocomagent==1.3.1`、`agentscope==2.0.11`（`BocomAgentFramework` tag `v1.3.1`）；升级 MUST 单独变更并回归适配层。SDK 上游来源为 `BocomAgentFramework`，运行与验收口径 MUST 以 whl 制品为准。

#### Scenario: 基线对齐

- **GIVEN** 本地存在 SDK 源码仓库、历史文档与已发布的 SDK whl
- **WHEN** 确定平台依赖与运行形态
- **THEN** `config/sdk-requirements.txt` 与 `pyproject.toml` MUST 声明 `bocomagent==1.3.1`、`agentscope==2.0.11`
- **AND** `runtime/` 只承载 SDK starter 运行资产（agent_configs、micro_config、middlewares、models、plugins、tools），MUST NOT 复制 whl 覆盖的框架源码
- **AND** 发布分支已完成的 MCP 2.x 改造 MUST NOT 在平台仓库重复实施

#### Scenario: 文档与代码冲突

- **GIVEN** 历史文档写 AgentScope 2.0.5、`CONFIG_SOURCE=file`，而最新 SDK 与 `.env.local` 给出 `database`
- **WHEN** 确定版本与配置模式
- **THEN** MUST 以最新 SDK whl 与 compose 中的 `CONFIG_SOURCE=database` 为准
- **AND** 冲突项 MUST 在 `docs/` 的差异说明中登记，不得回退到旧口径

### Requirement: SDK 制品与版本替换

平台集成工程 MUST 通过本地 `wheels/` 目录或 `BOCOM_WHEEL_INDEX` 私有源获取 whl，发行名与导入名 MUST 均为 `bocomagent`，并在所有依赖声明中保持一致。SDK 版本更新时 MUST 支持基于已有镜像快速替换。

#### Scenario: 版本一致性校验

- **GIVEN** 工程同时存在 `pyproject.toml`、`config/sdk-requirements.txt` 与容器构建参数
- **WHEN** 执行依赖安装或 CI 构建
- **THEN** 所有来源 MUST 声明 `bocomagent`、`agentscope` 且不锁定版本
- **AND** whl 发行名/导入名 MUST 与依赖声明一致，不得出现拼写冲突

#### Scenario: 制品获取路径

- **GIVEN** 本地 `wheels/` 目录已有最新 `bocomagent-*.whl` 或其依赖 whl
- **WHEN** 构建平台镜像
- **THEN** Dockerfile MUST 支持通过 `BOCOM_WHEEL_INDEX` 注入私有源完成安装
- **AND** 容器启动验收 MUST 在真实 whl 安装后执行，MUST NOT 用 mock 模块替代 SDK 依赖

#### Scenario: 快速替换 SDK 版本

- **GIVEN** 已有 `bocomadp:latest` 镜像与新版本 SDK whl
- **WHEN** 执行 SDK 版本升级
- **THEN** `Dockerfile.sdk-update` MUST 基于已有镜像替换 SDK，并同步更新平台包元数据
- **AND** 替换后 MUST 通过 `pip check`，且 `create_app()` MUST 可成功装配

### Requirement: whl 扩展边界

平台集成工程 MUST NOT 修改 whl 内的 HTTP 路由、中间件、装配时序与运行态/管理态表结构；平台差异 MUST 通过 `src/bocomadp/`、`runtime/` 与允许的配置目录承接。

#### Scenario: 平台特有路由的承接

- **GIVEN** 存量平台存在 SDK 未提供的管理路由
- **WHEN** 迁移该路由
- **THEN** 工程 MUST 优先复用 SDK `/api/manage/*` 与 `/api/sessions/*` 能力
- **AND** 无法承接的平台路由 MUST 以 `src/bocomadp/routers/` 独立路由实现，由 `runtime/main.py` 在 `create_app()` 之后 `include_router`
- **AND** MUST NOT 复制或改写 whl 内路由

#### Scenario: 配置真源检查

- **GIVEN** 开发者需要变更 Agent、模型、工具、技能或中间件行为
- **WHEN** 提交变更
- **THEN** 变更 MUST 落在 `runtime/agent_configs/`、`runtime/models/*.yaml`、`runtime/micro_config/.env.*`、`src/bocomadp/config_mount/` 或平台服务层之一
- **AND** MUST NOT 直接修改已安装 whl 内文件
- **AND** 管理端 API MUST NOT 改写 SDK 的 6 张管理态表

### Requirement: patch_toolkit 启动门禁

所有脱离 SDK `app.main` 的自定义装配入口 MUST 在创建 Agent 或 Toolkit 之前调用 `patch_toolkit()`，并断言 `agent_factories > 0`；标准入口 MUST 复用同一自检。

#### Scenario: 自定义入口启动

- **GIVEN** 一个调试脚本或自定义服务入口绕过 `app.main`
- **WHEN** 入口初始化装配
- **THEN** `patch_toolkit()` MUST 先于任何 Agent 构造执行
- **AND** 启动自检 MUST 断言 `agent_factories > 0`
- **AND** 断言失败时 MUST 以非零状态退出并输出明确错误

#### Scenario: 标准入口启动

- **GIVEN** 容器使用 `runtime/main.py` 拉起服务
- **WHEN** 服务启动完成
- **THEN** `runtime/main.py` MUST 调用 `bocomagent.app.main.create_app()` 并挂载平台路由
- **AND** 标准入口与自定义入口 MUST 复用同一套装配自检，避免行为漂移
- **AND** 共享自检函数 MUST 是唯一实现，标准入口 MUST NOT 另行内联相同逻辑

### Requirement: 能力覆盖三档

平台侧能力覆盖 MUST 按 SDK 已有程度分档处理：SDK 已有等价能力 MUST 直接复用，不得重建第二套；SDK 半成品或仅提供扩展点的能力 MUST 由平台封装增强且不得改 whl；SDK 没有而原平台有的能力 MUST 逐项在 `design.md` 标明保留自建或明确放弃，不得悬空。

#### Scenario: A 档能力直接复用

- **GIVEN** Agent CRUD/执行、会话消息/SSE/cancel、AG-UI、HITL、工具/MCP、编排、workspace、模型列表、trace、GUWP 业务身份、跨实例 REST/MCP 调用
- **WHEN** 平台需要对外提供这些能力
- **THEN** MUST 调用 SDK 现有路由或工厂，MUST NOT 在 `src/bocomadp/` 复制等价实现

#### Scenario: C 档能力逐项定性

- **GIVEN** Agent 模板/市场/工厂、调度、知识库管理、token 预算与用量、统一审计、跨实例协议
- **WHEN** 确定迁移范围
- **THEN** 每项 MUST 在 `design.md` 有明确的保留自建或放弃结论
- **AND** 保留项 MUST 在 `tasks.md` 有对应任务，放弃项 MUST 在 Non-Goals 中登记

#### Scenario: 场景能力依据核验

- **GIVEN** 场景前端提出的能力诉求，以及原平台后端是否具备的证据
- **WHEN** 确定接入范围
- **THEN** 有原平台后端证据的能力 MUST 按看齐迁移
- **AND** 无后端证据的能力 MUST 标注为场景新增并单独决策
- **AND** 前端演示数据 MUST NOT 作为原平台能力依据

#### Scenario: 框架与场景实现隔离

- **GIVEN** 平台通用场景框架 `src/bocomadp/scenarios/` 与场景实现目录 `src/bocomadp/scenarios_builtin/<scene_code>/`
- **WHEN** 接入新场景或审查代码
- **THEN** 框架层 MUST NOT 含任何场景的路径、事件名、状态字段或业务枚举
- **AND** 具体场景封装 MUST 落在独立场景目录或独立包
- **AND** 新增场景 MUST NOT 要求修改框架层、`routers/` 或 `services/`

#### Scenario: 场景智能体 ID 申请

- **GIVEN** 一个业务场景以业务 `scene_code` 注册
- **WHEN** 场景申请专用智能体
- **THEN** 平台 MUST 调用 SDK `POST /api/manage/agents` 创建智能体并持久化「统一场景码 → 固定 `agent_code`」绑定
- **AND** 重复申请 MUST 幂等，不得产生重复智能体
- **AND** 该能力 MUST 标注为平台新增，MUST NOT 声称原平台已有

#### Scenario: 两类场景码隔离

- **GIVEN** 统一场景码与 ELLM 场景码同名概念
- **WHEN** 配置场景与模型凭证
- **THEN** 统一场景码 MUST 用于场景标识与智能体绑定
- **AND** ELLM 场景码 MUST 仅用于向 `createSceneApiKey.do` 申请 API key
- **AND** 多场景 MAY 映射同一 ELLM 场景码，MUST NOT 因此建立错误的场景绑定

#### Scenario: 单套配置与版本命名

- **GIVEN** 多个场景的智能体配置与单一 `BAGENT_CONFIG_DIR`
- **WHEN** 组织配置或生成版本号
- **THEN** 所有场景 Agent MUST 共用单一 `agents.yml`，以 `<scene>_<name>` 前缀规避同名覆盖
- **AND** 智能体版本号 MUST 采用 `vYYYYMMDD.N` 格式，由平台生成，同日递增、跨日重置
- **AND** MUST NOT 用 `agent_code` 后缀承载版本语义

#### Scenario: 平台 agent_code 与 SDK 身份隔离

- **GIVEN** 平台对外身份与 SDK 生成标识同时存在
- **WHEN** 创建场景智能体或调用 SDK manage API
- **THEN** 平台对外身份 MUST 使用与 SDK 同名的 `agent_code`，由平台生成且创建后不可变
- **AND** SDK 后端生成的 32 位 `agent_code` MUST 仅持久化用于导入导出身份判定，MUST NOT 暴露为平台对外身份
- **AND** SDK 返回 409 时 MUST 回读 SDK 真实 `agent_code` 与 `agent_code`，MUST NOT 臆造内部 id 作为业务键
