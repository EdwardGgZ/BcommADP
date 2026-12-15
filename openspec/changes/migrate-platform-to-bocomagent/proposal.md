# Change: 平台集成框架迁移至 BocomAgentFramework SDK

## Why

原平台集成框架以 AgentScope 2.0 为核心，企业能力通过 `examples/agent_service/bocomadp/` 的注册/注入方式叠加，代码量与装配复杂度高。目标 SDK 是同一内核上的配置化服务平台（`bocomagent` whl + starter 运行资产），概念层基本 1:1，但服务契约与配置真源差异显著。基于 SDK 后平台代码大幅收敛，旧架构可整体舍弃。因此本变更以当前状态重建干净仓库基线，只保留 SDK 集成平台代码与运行资产，形成单一首次提交；SDK 以 whl 消费，数据库与缓存、平台、控制台通过 `docker compose` 一键启动。

## What Changes

- 重建仓库基线：清除原 AgentScope 平台源码与历史，只保留 SDK 集成平台代码，形成单一首次提交；README 与依赖声明按新定位重写。
- SDK 以 whl 消费：固定基线 `bocomagent==1.3.1`、`agentscope==2.0.11`（`BocomAgentFramework` tag `v1.3.1`）；制品走本地 `wheels/` 或 `BOCOM_WHEEL_INDEX` 私有源；SDK starter 运行资产复制到 `runtime/`，不复制 whl 覆盖的框架源码。提供 `Dockerfile.sdk-update` 基于已有镜像替换 SDK 版本，升级后回归适配层。
- 容器化部署：新增 `Dockerfile` 与 `docker-compose.yml`，一键启动 MySQL 8.4.6、Redis 7.4、platform、console 四个服务；SQL 初始化脚本纳入 `deploy/mysql/init/`。本地 Mock 服务（FAQ 9400、ELLM 9200、GUWP 9300）作为独立 compose profile 按需启用，不作为四服务启动前提；资产复制到 `deploy/mock/` 并改造为容器可达。
- 控制台接入：恢复原架构通用控制台到 `web/`，nginx 将 `/api` 代理到平台容器并支持 SSE 长连接。
- 平台服务适配：`ManageClient` 封装 `/api/manage/*`；`AgentService` 完成 CRUD 与复制；`SkillService` / `ToolService` 完成技能与 MCP 工具列表、绑定、解绑；对外 `agent_code` 映射 SDK `agent_code`。
- 配置挂载与存量迁移：`ConfigMountPlan` 渲染 `agents.yml`、`skills.yml`、`middlewares.yml`、`remote_expose.yml` 与 `.env.bocomadp`；旧 Agent JSON 导出转为 SDK 配置目录与 manage 创建载荷。
- 编排与一句话创建：平台编排以 SDK 意图（`intent_node` + `intent_skill_mapping`）为唯一真源，不新增编排表；可配置执行 7 种模式（`ROUTING` / `PIPELINE_SEQUENTIAL` / `PIPELINE_PARALLEL` / `PIPELINE_LOOP` / `MSGHUB` / `DEBATE` / `TODO_LIST`），`SINGLE_AGENT` 视为单智能体，`SUPERVISOR` / `GRAPH` 需启动期预装配、不通过配置创建。一句话创建工具 `create_agent_app` 自动或显式选择单智能体/编排模式并回滚失败创建；旧团队路由、团队表与旧模板类型移除且不保留兼容层，被编排引用智能体删除返回 409。
- 关键口径收敛：管理端走内网网关 + `X-Admin-Token`，不接 GUWP；业务 API 保留开放访问语义，GUWP 身份仅用于审计与用量；`local_tools` 默认可用，`tool_permission` 只约束 MCP/企业/高风险工具；SkillHub 仅作下载源；用户级记忆灰度本期不做；AG-UI 作为平台内部标准协议。
- 能力覆盖取舍：按 SDK 已有程度分三档——A 档直接复用 SDK 运行态主链路，B 档由平台封装 SDK 半成品与扩展点，C 档逐项决定保留自建（模板/市场/工厂、编排适配、调度、知识库、token 预算、审计、凭证、模型一致性）或明确放弃（TTS、渠道、图片理解、用户级记忆灰度、原 A2A 协议）；跨实例调用复用 SDK `/agents/invoke` + `remote_expose.yml` 白名单。
- 场景框架与场景实现隔离：平台只提供 `src/bocomadp/scenarios/` 通用框架（注册、契约、事件映射、状态机、身份映射），具体场景落 `src/bocomadp/scenarios_builtin/<scene_code>/` 或独立包；深度研究只是第一个示例，其 `/api/v1/research/*`、`plan/step` 事件与状态机 MUST NOT 写进框架层。
- 职责边界：场景前后端独立开发、独立部署；智能体的创建/配置/执行/治理统一走平台，场景只引用固定 `agent_code`，不自建 Agent 管理体系或身份/事件/报告存储。
- 场景智能体 ID 申请（平台新增）：按 ELLM `scene_code` 申请专用智能体并建立场景到固定 `agent_code` 的幂等绑定；平台版本归属、SDK Agent 场景字段与 ELLM 凭证共用同一场景码，未归属智能体使用显式 `unscoped` 无归属作用域。原平台无此机制，属新增能力。
- 场景前端接入：深度研究前端（`/home/zhenggong/Bocomm_DeepResearch`）以固定 `agent_code` 接入，由场景实现封装 AG-UI → 场景事件映射与 `/api/v1/research/tasks/*` 状态机；运营报表、用量统计、知识库、文档解析、产物打包、审批人角色按原平台后端证据看齐；报告管理、成果模板、数据源、通知、用户偏好、通用管理员权限无原平台后端依据，标为场景新增并逐项决策。
- deer-flow 研究引擎（`/home/zhenggong/deer-flow`）定位为算法参考或独立外部服务：其 LangGraph 多角色编排、计划中断恢复、Bocom 搜索工具链、报告与看板统计可供任务 47–58 参考；不作为平台底座，不并入默认 compose，不共享存储，不覆盖 AG-UI 与 GUWP 口径。
- 场景演进目标：按 A/B/C 三档收敛为「平台统一网关 + 场景插件」——A 档（会话/消息/SSE/身份/上传下载）去掉场景透传走平台，B 档（附件绑定/执行轨迹/导出/通知/监控/权限）平台统一补，C 档（任务状态机/计划确认/配置模板数据源/报告版本引用/事件映射）做可注册插件；轻量场景后端仅作过渡兼容层。
- 智能体版本与配置组织：多场景 Agent 共用单一 `BAGENT_CONFIG_DIR/agents.yml`，按 `<scene>_<name>` 前缀隔离；平台侧自建 `platform_agent_version` 表与导出包归档，版本号用 `vYYYYMMDD.N`（同日递增、跨日重置）。每个新建智能体立即记录首版本；复制生成新身份与全新版本线（默认落入无归属开发空间，可携带目标场景归档），原智能体及历史不变；支持按场景切回历史版本且只影响该场景，不改 whl、不重启进程。
- 生产身份与事务存储：平台统一对外 `agent_code`（与 SDK 同名同义），SDK 32 位标识 `sdk_agent_id` 单独持久化用于导入导出；身份/绑定/版本三表落在 MySQL 同事务（`OB_MYSQL_*`），取代原进程内 JSON 存储。
- 质量门禁：建立 21 个核心单测、CI 冒烟、真实 whl 容器启动验收、同输入回放、影子双跑、灰度与回滚演练，最后归档 OpenSpec 变更。

## Capabilities

### New Capabilities

- `sdk-integration`：whl 消费形态、固定基线版本对齐、扩展边界与 `patch_toolkit()` 启动门禁。
- `agent-config-migration`：Agent/场景配置挂载、工具/技能/记忆迁移、编排映射与显式调用。
- `platform-service-adapter`：会话契约、标识映射、身份与鉴权分层、本地存储与一键部署、控制台前端接入。
- `quality-gates-and-cutover`：分层测试、容器制品验收、回放双跑灰度、回滚与归档门禁。

### Modified Capabilities

- 无（本仓库为新建工作目录，首次建立规格基线）。

## Impact

- **代码**：新仓库只保留 `src/bocomadp/`、`runtime/`、`scripts/`、`web/`；原 AgentScope 适配包整体舍弃。平台路由由 `runtime/main.py` 在 SDK `create_app()` 之后挂载。
- **配置**：`runtime/agent_configs/`、`runtime/models/*.yaml`、`runtime/micro_config/.env.*` 与 `src/bocomadp/config_mount/` 为真源；`config/sdk-requirements.txt`、`config/local-storage.env` 声明本地依赖与存储基线。
- **API**：会话与消息切为 `/api/sessions` + `/api/sessions/{id}/messages` + `/stream`；管理端走 `/api/manage/*` + `X-Admin-Token`；平台管理路由独立挂载，不改 whl 路由。
- **基础设施**：`docker compose` 一键启动 MySQL、Redis、platform、console；生产通过环境变量切换行内基础设施，代码不变。
- **兼容性**：上游调用方与场景前端需按新契约适配；TTS、渠道 Channel、行内真实基础设施与微应用通道联调不在本期范围。
- **风险**：真实 whl 容器启动是首要阻塞；`SUPERVISOR` / `GRAPH` 需后端预装配且不纳入配置化编排；控制台旧 API 兼容层尚未完成；C 档保留项需逐条落地，放弃项需防止隐含实现。
