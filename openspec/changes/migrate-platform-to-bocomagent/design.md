# Design: 迁移至 BocomAgentFramework SDK（干净基线 + 容器化）

## Context

源框架是 AgentScope 2.0 上的企业集成层：核心 SDK + `create_app` 服务层 + `examples/agent_service/bocomadp/` 适配包。目标改为以 whl 消费 BocomAgentFramework：固定 SDK tag `v1.3.1`（`bocomagent==1.3.1`、`agentscope==2.0.11`），starter 运行资产复制到 `runtime/`，平台自身代码只保留 `src/bocomadp/`、`scripts/`、`deploy/` 与部署文件。旧架构整体舍弃，仓库重置为单一首次提交。

已确认的关键事实与口径：

- SDK 以 whl 形态消费，whl 内路由、中间件、装配时序与 6 张管理态表结构不可改；平台差异经 `src/bocomadp/`、`runtime/` 与允许的配置目录承接。
- 配置采用 `CONFIG_SOURCE=database` + `CONFIG_SEED_FROM_FILES=true`；database 模式下 `agent` 字段已可下发，历史 `_convert_mng_configs` 缺口不再作为回退理由。
- 管理态 6 张表由框架创建并独占写入；平台管理 API 只读写 SDK 配置表与业务侧自建表。
- 编排以 SDK 意图（`intent_node` + `intent_skill_mapping`）为唯一真源；平台可配置创建/编辑 7 种可执行模式（`ROUTING` / `PIPELINE_SEQUENTIAL` / `PIPELINE_PARALLEL` / `PIPELINE_LOOP` / `MSGHUB` / `DEBATE` / `TODO_LIST`），`SINGLE_AGENT` 视为单智能体，`SUPERVISOR` / `GRAPH` 需启动期预装配、不通过配置创建。
- 本地运行形态为 `docker compose` 四服务（MySQL、Redis、platform、console），不依赖 `mock/start.sh --all` 六服务作为启动前提；FAQ/ELLM 等 mock 通过独立 compose profile 按需启用，不进入默认基线。
- SDK 已可直接承接运行态主链路（Agent CRUD/执行、会话消息/SSE/cancel、AG-UI、HITL、工具/MCP、10 种编排、workspace、模型列表、OTel trace、GUWP 业务身份）；原平台的产品化管理能力大半不在 whl 内，需逐项决定平台自建或放弃。
- 任务清单按条目推进。

## Goals / Non-Goals

**Goals**

1. 以当前 SDK 集成状态重建干净仓库基线，平台代码最小化。
2. 以最新 SDK 源码构建 whl，声明本地存储配置，保证镜像可重复构建。
3. 容器一键启动 MySQL、Redis、platform、console，控制台可访问平台。
4. 完成平台管理契约、配置挂载、存量迁移与编排映射的最小闭环。
5. 建立单测、CI、回放、双跑、灰度与回滚的验收门禁。

**Non-Goals**

1. 不复制或修改 SDK whl 内源码，不 fork 框架。
2. 不保留旧 AgentScope 平台代码与仓库历史。
3. 本期不接行内 OceanBase/GUWP/ELLM/对象存储/记忆服务（只留切换清单）。
4. 本期不做 TTS、渠道 Channel、真实微应用通道联调、用户级记忆灰度。
5. 不按日期或阶段组织任务，按 OpenSpec 任务条目逐条推进。

## Decisions

### D1：干净仓库基线

- **Decision**：清除原平台源码与历史，单一首次提交；README、`pyproject.toml` 按 SDK 集成平台重写。
- **Rationale**：基于 SDK 后平台代码大幅收敛，旧架构无保留价值；保留旧历史会污染依赖与目录边界。
- **Alternatives**：在原平台上增量改造——双轨装配与依赖冲突，否决。

### D2：SDK 消费形态与版本对齐

- **Decision**：固定 SDK 基线 `bocomagent==1.3.1`、`agentscope==2.0.11`（tag `v1.3.1`）；`wheels/` 本地放置或 `BOCOM_WHEEL_INDEX` 私有源注入；发行名与导入名均为 `bocomagent`。提供 `Dockerfile.sdk-update` 基于已有镜像替换 SDK 版本，替换时同步更新平台包元数据并通过 `pip check`。
- **Rationale**：平台适配层已按 1.3.1 收敛，固定稳定 tag 可避免上游漂移带来的反复回归；SDK 升级时再单独变更适配层。
- **Alternatives**：跟随最新源码——适配层随上游漂移反复回归，否决；复制 SDK 源码进仓库——破坏 whl 边界与升级路径，否决。

### D3：运行资产与启动入口

- **Decision**：复制 SDK starter 的 `agent_configs`、`micro_config`、`middlewares`、`models`、`plugins`、`tools` 到 `runtime/`；`runtime/main.py` 调用 `bocomagent.app.main.create_app()`，再 `include_router` 挂载平台路由。
- **Rationale**：保留 SDK 原生装配时序，平台路由独立叠加，避免改 whl。
- **Alternatives**：平台自建 app 全量装配——重复框架启动逻辑，否决。

### D4：`patch_toolkit()` 启动门禁

- **Decision**：自定义入口统一先 `patch_toolkit()`，再断言 `agent_factories > 0`；标准入口复用同一自检。
- **Rationale**：SDK 源码没有硬断言，只有文档红线；缺少断言会导致本地调试入口静默失败。
- **Alternatives**：只在 `app.main` 保证——覆盖不到自定义入口，否决。

### D5：配置挂载与数据库模式

- **Decision**：`ConfigMountPlan` 渲染 `agents.yml`、`skills.yml`、`middlewares.yml`、`remote_expose.yml`、`.env.bocomadp`；初期 `CONFIG_SOURCE=database` + `CONFIG_SEED_FROM_FILES=true`，不依赖 file 模式 FileWatch。
- **Rationale**：database 模式经 manage 触发 `reload_scope` 与 Redis 版本广播，符合生产路径；`.py` 工具与 `.env` 仍按重启生效处理。
- **Alternatives**：只用 file 模式——无法验证生产配置路径，否决。

### D6：标识与服务契约

- **Decision**：平台对外 `agent_code` 等于 SDK `agent_code`，SDK 自生成 `agent_code` 不使用；旧 UUID 不保留。会话与消息走 `/api/sessions` + `/api/sessions/{id}/messages` + `/stream`。
- **Rationale**：两端都有管理端但定位不同；统一标识可避免双主键歧义。
- **Alternatives**：保留 UUID 做双映射——增加长期维护成本，否决。

### D7：身份与鉴权分层

- **Decision**：业务 API 以 GUWP 为唯一身份源，旧头彻底禁止；管理端走内网网关 + 独立运营账号 token（`X-Admin-Token`），不经 GUWP；保留原平台开放访问语义，GUWP 身份只用于审计与用量。
- **Rationale**：管理端与业务端身份来源不同，混用会导致越权与审计失真。
- **Alternatives**：管理端也走 GUWP——与内网运营账号体系冲突，否决。

### D8：工具、技能与记忆边界

- **Decision**：`local_tools` 默认可用；`tool_permission` 只约束 MCP / 企业 / 高风险工具；SkillHub 仅作下载包来源，安装/解绑走 manage；记忆只做 Agent 级开关，用户级灰度本期不做。
- **Rationale**：规避 SkillHub database 写库缺陷，并保留原平台“项目工具恒可用”语义。
- **Alternatives**：调用 `/skill/.../download` 写库分支——在 database 模式不热更，否决。

### D9：编排映射

- **Decision**：平台编排直接以 SDK `intent_node`（`pattern_type` / `sub_agent_names` / `max_rounds`）与 `intent_skill_mapping`（主控 `agent`）为唯一真源，不新增编排表；平台经 `/platform/orchestrations` 做字段转换、校验与 CRUD。可配置执行的模式限定为 `ROUTING`、`PIPELINE_SEQUENTIAL`、`PIPELINE_PARALLEL`、`PIPELINE_LOOP`、`MSGHUB`、`DEBATE`、`TODO_LIST`；`MSGHUB` / `DEBATE` 至少 2 个参与方，`TODO_LIST` 必须指定主控，`max_rounds` 仅 `MSGHUB` / `DEBATE`；`SINGLE_AGENT` 是单智能体不是编排；`SUPERVISOR` / `GRAPH` 依赖启动期预装配实例，平台拒绝通过配置创建或编辑。一句话创建工具 `create_agent_app` 在单智能体与 7 种可执行模式间按显式声明或确定性规则自动选择，成员经 manage 创建并记录首版本，失败逆序回滚。旧团队路由、旧团队表、`team` 模块与旧模板类型全部删除且不提供兼容层；被编排引用的智能体删除前校验并返回 409。
- **Rationale**：SDK 意图本身即执行与热更真源，平台只做产品化适配可避免双轨配置漂移；限定 7 种模式保证所有配置都能经 manage 落库执行，不必改 whl 或预装配实例。
- **Alternatives**：保留旧团队表并同步映射到 SDK 意图——双真源且冲突不可收敛，否决；把 `SUPERVISOR` / `GRAPH` 做成配置化模式——需要启动期预装配，超出允许扩展点，否决；保留旧 `/api/agents/{code}/team/*` 兼容路由——与彻底移除专家团概念冲突，否决。

### D10：容器化部署

- **Decision**：`docker-compose.yml` 定义 MySQL 8.4.6、Redis 7.4、platform、console 四服务；SQL 初始化放 `deploy/mysql/init/`；前端 nginx 代理 `/api` 并关闭缓冲、延长超时。
- **Rationale**：SQL 与 Redis 需随平台一键启动；console 需同源访问平台 API 与 SSE。
- **Alternatives**：依赖 `mock/start.sh --all` 六服务作为启动前提——与容器基线不符，否决。

### D11：质量门禁与归档

- **Decision**：21 个单测 + `docker compose config` 纳入 CI；真实 whl 容器启动、同输入回放、影子双跑、分批灰度与回滚演练作为割接门禁；最后按 OpenSpec 归档。
- **Rationale**：避免以 mock 依赖或未回放通过的状态宣称迁移完成。
- **Alternatives**：仅靠人工验证——不可重复，否决。

### D12：能力覆盖三档原则

- **Decision**：按 SDK 已有程度分三档处理。A 档（SDK 已有等价能力）平台只透出与适配，不重建第二套；B 档（SDK 有半成品/调试级能力或仅扩展点）平台封装增强，不改 whl；C 档（SDK 没有、原平台有）逐项明确自建或放弃，不允许悬空。
- **A 档**：Agent CRUD/执行、会话消息/SSE/cancel/续跑、AG-UI、技能绑定、本地工具/MCP、10 种编排、workspace 沙箱、模型列表/卡、OTel trace/BizLogger、GUWP 业务身份、跨实例 REST/MCP 调用。证据见 `bocom-agentscope/src/manage/router.py:693+`、`gateway/routes/messages.py:288-320,2034-2062,3043-3124`、`executor/strategy/pattern_type.py:11-58`、`gateway/routes/agent_invoke.py:76-170`。
- **B 档**：Agent 复制/导出导入、SkillHub 安装卸载、`tool_permission`、FAQ 短路/实体召回、文档与图片上传、凭证管理、记忆、编排配置适配（SDK 意图）、审计。
- **C 档**：逐项取舍见 D13–D18。
- **Rationale**：先判断 SDK 能否承接，再决定平台是否自建，避免重复实现与范围膨胀。
- **Alternatives**：按原平台模块逐一迁移——会把 whl 已有能力复制成双轨，否决。

### D13：产品化 Agent 能力保留

- **Decision**：Agent 模板、市场、发布审批、对话式工厂保留，平台侧自建；以 `/api/manage/*` 为 CRUD 底座，模板/市场元数据用业务侧自建表，模板类型仅 `agent`（单个智能体）与 `orchestration`（编排）；工厂工具用普通 Agent + `@tool` 实现；Agent 复制通过读取源 profile 并创建新 `agent_code` 封装，编排模板按快照重建成员与意图映射。模板收录与使用规则见 D28。
- **Rationale**：`manage/resources.py:108-188` 资源白名单无 `agent_template`、`market`、`factory`；这四项是原平台必要产品能力，SDK 调试管理台无法替代。
- **Alternatives**：完全依赖 SDK 管理台——缺失模板/市场/工厂，否决。

### D14：调度、知识库与量化能力保留

- **Decision**：定时调度 schedule、知识库管理与文档召回闭环、平台级 token 预算与 `agent_code + scenario_id` 用量统计、统一管理端审计查询均保留为平台侧自建能力，纳入任务清单。
- **Rationale**：SDK 全仓无 cron/scheduler（只有 `webhook/` 事件回调）；`app/api/routers.py:15-31` 未挂载 knowledge 路由；SDK 只有局部 token 限制，无按 Agent/scenario 的预算 API；审计只有操作人列与 HITL 审计表，无统一查询接口。
- **Alternatives**：本期砍掉——原平台已具备且业务依赖，直接放弃会形成功能倒退，否决。

### D15：跨实例调用以 SDK 原生能力承接

- **Decision**：跨实例调用复用 SDK `/agents/invoke` 与 `/agents/discovery` 及 `remote_expose.yml` 白名单，不重建原平台自研 A2A 协议与注册表；`allow_hitl_bypass` 必须服务方授权与调用方声明同时成立。
- **Rationale**：`Agent.md:73,670` 明确自研 A2A 适配已移除，SDK REST/MCP 跨实例链路完整（`agent_invoke.py:76-170`）；白名单 fail-closed，发现即授权。
- **Alternatives**：在平台侧重建 A2A 注册表——与 SDK 能力重复且破坏统一契约，否决。

### D16：明确放弃的能力

- **Decision**：TTS、IM 渠道 Channel（飞书/钉钉/Discord）、图片理解/OCR、真实微应用通道联调、用户级记忆灰度本期不做；原 A2A 协议按 D15 由 SDK 跨实例能力替代，不单独实现。
- **Rationale**：SDK 无 TTS/Channel 模块（`Agent.md:73`），`model_registry.py:13-14` 明确无多模态运行链路；这些在 AGENTS.md 与本变更 Non-Goals 中已为范围外。
- **Alternatives**：本期自研——超出交付范围，否决。

### D17：mock 服务按需接入

- **Decision**：默认 compose 四服务不变；mock 服务不进入 compose，统一由 `deploy/mock/start.sh` 以本地进程按需启停。FAQ 9400、ELLM 9200、GUWP 9300、SkillHub 9090、JiaoXin MCP 8080、Memory 9401 可独立启用；平台侧地址通过 `.env.*` 或进程环境变量注入，OSS 无 mock 走本地降级。
- **Rationale**：FAQ/召回与身份链路需要本地闭环，但 mock 不是 SDK 运行依赖；本地进程直连 `127.0.0.1` 即可验收，不必为联调工具额外构建镜像或占用 compose 服务名。平台仍在容器中时用 `host.docker.internal` 访问宿主机端口。
- **Alternatives**：用 compose profile 托管 mock——需额外镜像与网络配置，且与本地进程调试、外网模型直连场景冲突；完全不接——FAQ/召回与身份链路无法本地验收，均否决。

### D18：mock 本地进程网络口径

- **Decision**：mock 脚本由 `start.sh` 在本地进程启动；平台本地进程用 `127.0.0.1` 访问，平台仍在容器中时用 `host.docker.internal` 访问宿主机端口，不再使用 compose service 名。GUWP 与 SkillHub 保留 `MOCK_*_HOST` 可配置绑定。
- **Rationale**：mock 不进 compose 后 service 名 DNS 不再存在；容器内 `127.0.0.1` 指向容器自身，必须经 host-gateway 到宿主机。
- **Alternatives**：用 `network_mode: host` 把平台挂到宿主机网络——破坏 compose 隔离与端口映射，否决。

### D19：场景接入与原平台能力依据

- **Decision**：场景前端的 Agent 配置固定，平台对外只给 `agent_code`（映射 SDK `agent_code`）；场景业务配置由场景后端持有，前端不直接改 Agent 配置。深度研究前端 `/home/zhenggong/Bocomm_DeepResearch` 当前为纯演示工程（`src/` 零 `fetch`/`EventSource`，枚举写死在 `src/data.js:3-100`），接入时由平台提供适配层：固定 `agent_code`、AG-UI → 场景事件映射、`/api/v1/research/tasks/*` 状态机封装。
- **看齐原平台（有后端证据，任务 50–55）**：运营报表（`/home/zhenggong/agentscope/examples/agent_service/bocomadp/routers/agent_report.py:26-78` 与 `agent_report_service.py:279-290,394-401`）、用量统计（`routers/session_usage.py:4-24`）、知识库与跨知识搜索（`src/agentscope/app/_router/_knowledge_base.py:1-9,56-60`、`bocomadp/routers/agent_cross_search_config.py:1-10`、`agent_cross_search_refs.py`）、文档上传解析（`bocomadp/uploads/file_conversion.py:2-24`）、产物打包下载（`bocomadp/routers/oss_download.py:2-16`）、单一 reviewer 角色白名单（`bocomadp/role_store.py:1-20`、`routers/market.py:34-40,434-440`）。
- **场景新增（原平台无依据，任务 57）**：研究报告管理（列表/正文/版本/导出/分享/归档）、成果模板实体、数据源启停、通知公告、用户偏好后端、通用管理员权限配置、完整研究任务两段式状态机。原平台仅有 plan/HITL 面板（`examples/web_ui/frontend/src/pages/chat/ChatViewport.tsx:217,292-297`）与团队计划工具（`bocomadp/team/tools.py:41-49,198-230`），不能据此声称具备完整业务流。
- **Rationale**：用户要求「看齐原平台」，但必须区分后端真实能力与前端演示；把没有依据的能力标成看齐会造成虚假验收。
- **Alternatives**：把前端演示数据当作原平台能力直接迁移——会以演示态冒充实现，否决。

### D20：AG-UI 与场景事件协议

- **Decision**：平台内部 MUST 使用 AG-UI，场景前端约定的 `plan`/`step`/`section`/`progress`/`done`/`error`/`ping` 事件由平台适配层映射，保留 `id:` 与 `Last-Event-ID` 重放；MUST NOT 让场景自定义事件成为平台内部协议。
- **Rationale**：SDK 事件为 `RUN_STARTED`/`TEXT_MESSAGE_CONTENT`/`TOOL_CALL_*`（`ag_ui_event.py:4-16`），深度研究前端 README 约定 8 类事件（`Bocomm_DeepResearch/README.md:298-318`），两者语义不同；平台规格已定「本期不开放场景自定义事件」。
- **Alternatives**：让 SDK 直接产出场景事件——需改 whl，违反红线，否决。

### D21：deer-flow 研究引擎定位

- **Decision**：`/home/zhenggong/deer-flow`（FastAPI + LangGraph 深度研究后端，已适配 ELLM/GUWP/Bocom 搜索/MinIO/PostgreSQL）MUST NOT 作为 BocomADP 平台底座或默认 compose 服务；定位为算法引擎参考或独立外部服务，由平台适配层之后接入。
- **Rationale**：其框架为 LangGraph + 自研 ReactLoop（`src/graph/builder.py:115-143`、`src/agents/agents.py:30-56`），非 AgentScope/AG-UI；SSE 为 `message_chunk`/`tool_calls`/`interrupt`/`phase_progress` 且无 `id:`/`Last-Event-ID`（`src/server/app.py:1679`、`docs/API_REFERENCE.md:97-104`）；无 `/api/v1`、无任务实体、无 `/research/tasks/*`；认证用 `X-User-Info`/`guwpToken`（`src/server/auth_middleware.py:4-12`），与 GUWP 唯一身份源冲突。其 compose 含 PostgreSQL/Nginx/MinIO/Next.js（`docker-compose.uat.yml:1-145`），端口与平台默认四服务冲突。
- **可借鉴**：多角色编排、计划中断恢复（`planner.py:268-270`）、Bocom 搜索工具链（`src/tools/bocom_search.py`）、报告持久化与看板统计（`SQL/002_create_reports_table.sql`、`src/server/dashboard_router.py:27-98`）；这些只作为任务 47–58 的实现参考，不直接迁移 DDL 或协议。
- **Alternatives**：把 deer-flow 合并为平台内部引擎——需改 whl 协议、共享存储且破坏 AG-UI 统一契约，否决；完全忽略其算法资产——重复造研究编排，否决。

### D22：场景框架与场景实现隔离

- **Decision**：平台 MUST 提供通用场景接入能力 `src/bocomadp/scenarios/`（contracts、identity、事件映射与状态机的通用机制）和场景智能体 ID 申请 API，只定义协议与通用机制；具体场景的前后端 MUST 放在场景自己的仓库，不进入平台仓库。深度研究场景的前端与后端实现放在 `/home/zhenggong/Bocomm_DeepResearch`：前端在既有 `src/`，后端新建 `backend/`，通过 HTTP 调用平台的场景接入 API 与 SDK 会话接口。平台管理路由 `routers/`、通用服务 `services/` 与框架层 MUST NOT 含深度研究的 `/api/v1/research/*`、`plan/step/section/progress/done` 等场景业务。
- **Rationale**：用户明确「深度研究只是一个场景举例，代码结构应该隔离」且要求「把深度研究的前后端放在 `/home/zhenggong/Bocomm_DeepResearch` 里」。场景前后端同仓可独立开发、独立部署；平台只收敛智能体治理与通用能力，避免被单场景污染。当前 `src/bocomadp/` 只有 `/platform/agents` 管理路由（`routers/agent.py:13`）与通用服务，无场景代码，可从零按隔离结构设计。
- **场景接入契约**：场景后端 MUST 声明 `scene_code`、持有平台分配的固定 `agent_code`、实现 AG-UI → 场景事件的映射与任务状态机，并通过 HTTP 调用平台；平台侧只提供契约定义、身份映射、智能体 ID 申请与共享服务接口。场景之间不得共享业务实现。
- **Alternatives**：把场景实现放平台 `scenarios_builtin/`——场景与平台同仓部署，违背独立开发要求，否决；在框架层直接实现深度研究路由与事件——单场景耦合，否决。

### D23：场景与智能体平台的职责边界

- **Decision**：场景前端与场景后端由各场景独立开发、独立部署；智能体的创建、配置、执行与治理统一走智能体平台。场景在平台创建好 Agent 后只引用固定 `agent_code`，不自行改 Agent 配置，也不自建 Agent 管理体系。场景后端 MUST 接入平台框架并复用共享服务（身份、事件、状态机、报告、知识库、用量、审计），MUST NOT 自建身份头、事件协议或报告存储。
- **Rationale**：场景自治可独立迭代，智能体统一治理避免配置真源分散；若场景完全不接平台框架，会像 deer-flow 一样协议/身份/存储各自为政，最终无法接入。
- **Alternatives**：全部走平台统一封装——平台被单场景业务污染，与 D22 冲突；智能体也由场景自建——配置真源分散、治理失效，否决。

### D24：场景智能体 ID 申请与绑定

- **Decision**：平台 MUST 提供按场景申请并绑定智能体 ID 的能力：场景码统一使用 ELLM `scene_code`，平台版本归属、SDK Agent 场景字段与 ELLM 凭证共用该值；未归属智能体使用保留值 `UNSCOPED_SCENE = "unscoped"`，MUST NOT 再设第二个统一场景码字段。场景注册时由平台调用 SDK manage API 创建专用智能体并持久化「场景 → 智能体」绑定；重复申请 MUST 幂等。一个 `scene_code` 下 MUST 允许多个不同用途的 `agent_code` 并存，绑定表 `platform_scene_binding` 主键为 `(scene_code, agent_code)`，每个 agent 各自持一条生效版本；按 `(scene_code, agent_code)` 幂等判定，MUST NOT 以「场景已有任意绑定」为由拒绝该场景的新 agent。用途继续由 `agent_code` 名称段、`agent_name` 与 `description` 表达。该能力 MUST 标注为平台新增，MUST NOT 声称看齐原平台。
- **表结构真源**：开发阶段平台元数据表可清库重建，表结构以 DDL 为唯一真源并幂等建表，MUST NOT 在初始化流程中执行列重命名或主键重建等运行期 ALTER 迁移。
- **依据**：原平台无此机制——`POST /agent/` 只做普通 CRUD 且 `agent_code` 由 `uuid4().hex` 服务端生成（`_common.py:19`、`_model/_agent.py:68-79`），创建请求无 scene_code 与 ID 申请字段（`_schema/agent.py:13-59`）；原平台 `scene_code` 是 ELLM 凭证字段，用于向 `createSceneApiKey.do` 申请 API key（`credential/ellm.py:64-68`、`providers/ellm_key.py:66-92`），不是申请智能体 ID；市场审批只针对发布上架与删除（`routers/market.py:8-9,655-684,996-1015`）；`_` 前缀是硬编码系统内置约定（`tool_catalog.py:25`、`main.py:289`）。SDK 侧 `agent_config.scene_code` 只是智能体自身属性列（`dao/config_models.py:76-78`），创建时 `agent_code` 仍由后端生成（`manage/router.py:822-823`），无按场景申请流程。
- **两类 scene_code MUST 区分**：ELLM 场景码（申请 API key）与统一场景码（场景标识）。场景注册使用统一场景码，并单独配置映射的 ELLM 场景码。
- **Alternatives**：把 ELLM 场景码当业务场景绑定——语义混用且无法区分多个场景共用同一 ELLM 码的情况，否决。

### D25：平台统一网关 + 场景插件演进

- **Decision**：深度研究等场景的能力按 A/B/C 三档归属，长期目标是「平台统一网关 + 场景插件」，不保留完整独立场景后端：
  - **A 档（平台已有，去掉场景透传）**：会话创建/查询、消息发送、SSE 流与 `Last-Event-ID` 重放、取消、HITL 确认、身份 `/auth/me`、文件上传/查看、会话产物下载。SDK 证据：`gateway/routes/sessions.py:48,76,101,122`、`messages.py:288,320,2034,3043-3079,3097`、`auth.py:29`、`upload.py:156,433,848,1036`、`session_files.py:161,195`。场景后端当前 `/me`、`/messages`、`/events`、`/cancel`、`/files` 均为这些能力的透传壳（`platform_client.py:49-112`、`routes_extra.py:167-194`），MUST 逐步删除。
  - **B 档（通用缺口，平台统一建设）**：会话-附件显式绑定、执行轨迹/process 时间线、报告导出任务抽象、通知中心/用户偏好、监控 KPI 与用户权限管理、统一响应/错误码/分页/限流。证据：README 5.9/5.10（`Bocomm_DeepResearch/README.md:275-292`）与 SDK 现有 `agent_invoke.py:142`、`session_files.py:161,195`。MUST NOT 由每个场景各写残缺版。
  - **C 档（场景特有，做插件）**：研究任务状态机与计划确认、研究配置 schema、模板章节结构、数据源启停策略、报告领域模型与版本/引用、AG-UI → 研究事件映射、研究专属监控维度。证据：`state.py:9-16,41-55`、`events.py:16-28`、`store.py:64-141`、`README.md:221-262,302-318`。这些 MUST 以可注册插件形态保留，场景后端只作为过渡兼容层。
- **上传/下载的边界**：传输与存储可平台化，语义解析与产物组织不可完全平台化。DOCX 报告需章节/引用/版本/baseVersion 冲突控制（`README.md:255,341-347`），Excel 需工作簿级解析，PPT 需模板页映射；平台负责统一 `fileId` 生命周期、解析状态回调、MIME 路由、会话绑定与产物清单，场景只声明解析策略。
- **两段式任务判断**：不是纯薄封装——技术实现 90% 是会话+消息，但"建任务不调 Agent、确认计划才创建会话"是场景交互语义（`app.py:92-153`）。状态机与计划确认归 C 档插件，底层通道归 A 档平台，retry/process 归 B 档平台 run 管理。
- **Rationale**：当前场景后端 28 条路由（`app.py:58-229`、`routes_extra.py:35-195`）中约 10 条是 A 档透传、9 条是 B 档平台缺口、9 条才是 C 档场景灵魂；长期保留会造成重复建设、能力残缺、数据不一致。但直接删掉后端会让前端自己维护状态机与断线重放，报告/模板/数据源退化为浏览器内存状态，多用户多设备不可共享。
- **演进顺序**：①删 A 档透传 → ②平台补 B 档缺口 → ③C 档插件化并按 `sceneCode` 加载 → ④前端只对接一个 `/api/v1` 网关、不再感知 `DR_PLATFORM_BASE_URL` → ⑤轻量场景后端仅作过渡兼容层逐步下线。
- **Alternatives**：前端直连平台且不补能力——丢失任务快照、计划确认、事件语义、报告版本/引用、模板/数据源共享，否决；场景保留完整后端——A/B 档重复建设，否决。

### D26：智能体版本与配置组织

- **Decision**：SDK 层面的多场景智能体配置 MUST 共用单一配置根：file 模式为 `BAGENT_CONFIG_DIR` 下固定 `agents.yml` 单文件，database 模式为同一数据库（`bootstrap.py:71-73`、`config_loader.py:93-94,135-141`）。SDK MUST NOT 视为按场景分目录/分文件；`scene_code` 只是 agent 自身的单值凭证字段（`agent_spec.py:82-86`），`app_id` 运行态锁死 `default`（`common/config.py:418-419`），二者都不是配置分区键。场景归属与版本 MUST 由平台侧注册表管理，不侵入 SDK 配置结构。
- **版本号规则**：智能体版本号 MUST 采用「日期 + 当日第几版」格式：`vYYYYMMDD.N`，例如 `v20261202.1`、`v20261202.2`。`N` 从 1 起，同一 `agent_code` 同一日期内递增；跨日期重新从 1 起。版本号由平台生成，MUST NOT 由调用方传入。
- **版本存储**：SDK 原地覆盖配置且无历史表（`store.py:573-597,819-824`、`config_models.py:413-434`），历史版本 MUST 存平台侧业务库 `platform_agent_version(agent_code, version_no, scene_code, payload_json, package_json, published, created_at)`，并用 SDK `POST /api/manage/agents/export` 导出包含 skills/tools 绑定的完整包按版本号归档（`manage/router.py:401-437`、`transfer.py:43-44`）。SDK `agent_config.version` 字段可顺带写入版本号便于排查，但 MUST NOT 作为真源。
- **场景码来源**：版本归属的 `scene_code` MUST 取智能体绑定的 ELLM 凭证 `scene_code`（`products/credentials.py:resolve_agent_scene_code`，经 `agent_credentials` 绑定解析），MUST NOT 用 `agent_code` 代替——一个 `scene_code` 可对应多个 `agent_code`（同一场景的多个不同类型智能体，每个各自演进版本）。
- **无归属作用域**：未绑定 ELLM 凭证的智能体 MUST 归入保留场景码 `UNSCOPED_SCENE = "unscoped"`（语义为「没有场景码 = 无归属状态」），版本照常在创建与每次配置更新时生成，绑定落在 `(unscoped, agent_code)`。无归属 agent 的版本 MUST 可被任意业务场景绑定使用：切换只新增目标场景的 `(scene_code, agent_code)` 绑定行，不改写版本记录的 `unscoped` 归属，因此同一版本可被多个场景复用，不复制版本线。`unscoped` 与 ELLM 场景码形如 `P2024146` 不冲突（`scenarios/naming.py:UNSCOPED_SCENE`）。
- **版本组合标识**：版本对外展示 MUST 为 `agent_code@version_no`（如 `live-agent@v20261215.1`），由平台服务层统一补充 `version_display` 字段；存储主键仍是 `(agent_code, version_no)`，MUST NOT 把组合标识落成业务键。
- **按 agent 独立的当前版本**：`platform_scene_binding` 以 `(scene_code, agent_code)` 为主键，每个 agent 各自持一条生效绑定；切换某 agent 的版本 MUST 只 upsert 它自己的绑定行，MUST NOT 影响同场景其他 agent 的当前版本。场景版本列表与「使用中」标记 MUST 按 `agent_code` 区分（前端以 `agent_code → version_no` 映射标注），不得只保留单个当前绑定。
- **版本切换**：切换 MUST 只影响目标场景：按 `scene_code → version_no` 找到目标快照 → 从归档包取该 `agent_code` 的条目，经 `PUT /api/manage/agents/{agent_code}/profile` 写回同一 `agent_code`（含 skills/tools/config/hitl）→ 更新平台绑定。MUST NOT 用 SDK `POST /api/manage/agents/import` 做原地回滚——SDK 导入看到包内 `sdk_agent_id` 已存在会判为 `skipped` 不覆盖（`manage/service/transfer.py:_import_one`），回滚失效。database 模式下 manage 写入触发 `reload_scope` + Redis 广播，各实例自动刷新，MUST NOT 重启进程（`config_version.py:29-38,119-125`）。
- **版本列表口径**：`GET /platform/scenes/{scene_code}/versions` MUST 返回该场景码下所有 `agent_code` 的版本与无归属作用域（`unscoped`）版本（按创建时间排序），而非只返回当前绑定 agent 的版本；`current` 返回完整绑定记录（`scene_code/agent_code/version_no`），前端据此标注当前版本并只切未生效的版本。
- **会话版本边界**：会话表只有 `agent_code` 无版本列（`session.py:5-9`、`ddl.sql:6-15`），切版本后进行中的会话下次刷新会读到新配置。会话级版本锁定 MUST 由平台另行提供，本期默认不锁定。
- **命名约束**：MUST NOT 用 `agent__v1`/`agent__v2` 这类 `agent_code` 后缀承载版本——SDK 不解析版本语义（`ids.py:24-31`），每个后缀都会成为独立 Agent 并出现在 discovery 与 `remote_expose` 白名单（`agent_invoke.py:63-69`、`config_models.py:398-410`），扩大暴露面。
- **Rationale**：用户要求「智能体的创建版本需要记录，支持灵活切换场景使用的智能体版本号」；SDK 与原平台均无完整版本能力（原平台 publish 是市场上架审批，`routers/agent.py:1016-1018`），必须由平台新增。版本号用日期+序号兼顾可读、可排序、唯一，且与 SDK 无版本语义的 `agent_code` 解耦。
- **Alternatives**：把多场景拆成多套 `BAGENT_CONFIG_DIR`——需多进程且失去统一管理，否决；用 SDK `agent_config.version` 作真源——不自动维护且原地覆盖会丢历史，否决；用 `agent_code` 后缀承载版本——扩大暴露面，否决。

### D27：生产化身份模型与事务存储

- **Decision**：平台对外统一使用 `agent_code` 作为智能体身份，与 SDK `agent_code` 同名同义、创建后不可变；平台 API、路由参数、响应字段与产品存储字段 MUST NOT 再出现 `agent_id`。SDK 后端生成的 32 位标识统一命名为 `sdk_agent_id`（14 位日期时间 + 18 位随机 hex，`manage/parsers.py:46-52`），仅落 `platform_agent_identity.sdk_agent_id`，用于导入导出身份判定，MUST NOT 暴露为平台业务键。
- **三表事务**：平台元数据落在独立 `platform_*` 表（`platform_agent_identity`、`platform_scene_binding`、`platform_agent_version`），身份映射、场景绑定与版本记录在同一数据库事务内提交；SDK HTTP 调用在事务外完成，失败由 `agent_code` 唯一约束与幂等重试兜底。生产默认 `BOCOMADP_STORAGE_BACKEND=mysql`，复用 `OB_MYSQL_*` 连接运行态同一 MySQL 实例；测试与本地过渡用内存实现，接口同为 `PlatformRepository`。JSON 文件存储仅保留兼容，不再作为生产真源。
- **创建幂等**：场景智能体申请按 `scene_code` 加进程锁；`agent_code` 缺省由平台按 `<scene>_<name>` 生成；SDK 409 时回读 SDK 真实身份而非臆造 32 位 id，杜绝把 SDK 内部 `agent_code` 误当平台 `agent_code`（`routers/scenarios.py`）。
- **生成入口唯一**：`agent_code` MUST 只由平台生成，前端 MUST NOT 生成标识（不再用浏览器 UUID）。生成规则 `scenarios/naming.py:generated_agent_code`：`<scene>_<slug(name)>`，名称为中文等无 ASCII 段时退回 `<scene>_<8 位随机 hex>`；无归属作用域前缀 `unscoped`。创建入口 `POST /platform/agents` 与复制入口 `POST /platform/agents/{source}/copy` 未显式给码时按此生成，SDK 409 冲突时重新生成并重试，最多 3 次；显式传入 `agent_code` 时原样使用（供需要固定身份的调用方）。
- **Rationale**：SDK 不生成 `agent_code`，只校验调用方传入值并查重（`manage/router.py:799-821`）；`agent_code` 是 PUT 路径主键，天然不可变。原平台 `AgentData.id` 为服务端生成且表单不可编辑（`_agent.py:68-74`），平台 `agent_code` 由平台生成满足同一稳定性诉求。取消独立 `platform_agent_id` 可减少一层无意义映射。
- **Alternatives**：保留 `agent_id` 兼容别名——与 SDK 32 位标识撞名且违背单一身份口径，否决；引入独立 `platform_agent_code` 与 SDK `agent_code` 三向解耦——增加映射层且不改变不可变语义，否决；继续用进程内 JSON 存储——无法跨副本共享与事务提交，否决。

### D28：市场发布审核、审批人与删除审批

- **Decision**：市场准入与配置版本解耦：版本 = 配置快照，保存即产生，与审核无关；审核只决定是否进入市场展示（`platform_market_agents.status=published`）。`scene_code` 只表达场景归属与 ELLM 凭证参数（无场景码为无归属作用域 `unscoped`），与市场可见性无关；沿用原平台「创建即生效、默认开放访问」语义。
- **发布**：仅 owner（SDK `createdBy` 取自请求头 `X-User-ID`）可提交发布/撤回发布；发布弹窗部门、系统、业务条线、说明四项必填；提交写入 `platform_market_reviews(review_type=publish, status=pending)`，市场行置 `reviewing` 并从默认市场列表隐藏；重新发布复用同一审批记录并回到待审。
- **审批**：审批人来自 `platform_reviewers`（一行一个工号，冷启动种子 `admin`，末位保护至少保留一人）；`GET /api/agent/market/my-role` 以 `X-User-ID` 优先判定角色；非 reviewer 调用审批及名单接口 403。通过后市场行置 `published`；驳回必须填写理由，市场行置 `rejected`；已办结重复审批 409；审批通过不修改 SDK 运行态 `status`。
- **市场可见性**：`GET /api/agent/market` 默认仅返回 `published`，管理侧查状态传 `status=all`；`GET /platform/agents` 与 `GET /platform/agents/{agent_code}` 直接回传 `publish_status`（`not_submitted/pending/approved/rejected`）、`publish_info`、`review_reason` 与在途删除状态 `delete_status=pending`。
- **内置工厂可见性**：`_agent-creator` 是平台配置供给的内置智能体，只服务智能工作台的对话式创建；`AgentService.list_agents` MUST 将其从用户可见列表（含智能体开发、个人创建、编排成员选择）过滤，发布接口 MUST 返回 403；按 `agent_code` 读取 profile 与创建会话仍可用，工厂工具 `create_agent_app` 继续只绑定该内置 Agent。
- **删除审批**：`DELETE /platform/agents/{agent_code}` 按状态分流——未上架直删并清理平台关联记录；发布审批中 409；已上架（或发布审批已通过）写入 `review_type=delete` 待审并由审批人决定，通过后真删 SDK 智能体并清理平台记录，驳回保留智能体。
- **前端入口**：市场卡片对 reviewer 展示「收录」打开模板收录弹窗，模板类型仅「单个智能体（`agent`）」与「编排（`orchestration`）」；普通用户只保留「对话」。「智能体开发」按编排集合折叠展示被引用成员（成员不再单列），保留查看、编辑、调试、发布与删除能力；删除编排只删意图不删成员，被编排引用的智能体删除返回 409。
- **模板收录与复用**：收录仅 reviewer 可操作，单智能体模板引用 `source_agent_code` 并拒绝已被编排引用的成员（422）；编排模板选择已有编排 intent，保存意图元数据与成员基础配置快照（`name/agent_type/description/system_prompt/model_name/local_tools/config_json/hitl` 等，MUST NOT 含技能、工具绑定与凭证）并记录主控映射。模板页「使用模板」经 `POST /api/agent/template/{id}/use` 复制到当前用户的无归属开发空间：单智能体模板按来源配置创建新 `agent_code`；编排模板按快照为每个成员创建新 `agent_code`、重建意图与 `sub_agent_names`/主控映射，全部新建项记录首版本，失败回滚已创建项；MUST NOT 复制技能、工具绑定与凭证；已下架模板使用返回 404。
- **空数据契约**：市场、模板、编排及审核列表在无记录时 MUST 返回 200 与空集合（`items/agents/reviews` 为空数组、`total=0`），前端展示空状态且不得弹出请求失败提示；会话 AI 产物清单作为后台刷新，无产物或查询失败时前端同样不弹请求失败提示。
- **依据**：原平台 `routers/market.py` 发布审批、`market_review_store.py` 的 `(agent_id, review_type)` 复合键、`role_store.py` reviewer 白名单、`routers/agent.py` 删除分流与 `docs/智能体发布流程.md`。
- **Alternatives**：发布即上架（跳过审核）——与原平台市场准入口径不符，否决；用 `scene_code` 控制市场可见性——原平台 `scene_code` 仅用于 ELLM 凭证参数且无场景码应属无归属状态，否决。

### D29：配置链路向 SDK 1.3.1 收敛

- **Decision**：平台对外配置字段、路由参数与前端变量统一使用 `agent_code`/`agentCode`；SDK 内部 `agentId`/`agent_id` MUST NOT 暴露为平台身份。Agent 配置写入只接受 SDK 可写的 `name/description/system_prompt/model_name/scene_code/local_tools/config_json/hitl/status/version/is_default/sort_order`，`config_json` 只允许 `memory/context/workspace/knowledge` 四块，并使用 SDK pydantic 模型校验。
- **配置门面**：`GET/PUT /platform/agents/{agent_code}/profile` 与 `/skills`、`/tools` 绑定门面是前端唯一配置入口；平台不保留 `platform_agent_configs`、`memory_config`、`knowledge_compat`、`agent_configs` 等影子表，`react_config` 与跨检索配置链路删除。
- **知识库**：SDK `KnowledgeAgentPolicy` 的 `space_codes` 是唯一选库字段；平台知识库 CRUD/文档管理继续保留，但前端不再写 `space_code_list/team_space_code_list/psnl_category_id_list`，也不恢复 `owner_user_code` 自定义绑定链路。
- **会话与模型**：session 只使用 SDK `SessionCreate.title/agentCode`；模型与思考开关在 `POST /api/sessions/{id}/messages` 请求级传 `model/enableThinking`，凭证属于 provider/场景绑定，MUST NOT 写入 session 或聊天 payload。
- **自定义技能上传**：SDK 无浏览器上传端点，但有 `POST /api/manage/skills` 通用资源写入（可写 `content/skill_dir/tools/resources/local_tools/oss_url`）。平台保留上传入口，只做 SKILL.md/zip 解析与校验，正文写 SDK `skill_config`，绑定走 profile；不恢复 AES Token、标签直写与平台技能副本。
- **前端收敛**：删除未接真源的 mock 页面/菜单与重复弹窗组件；技能、工具、知识库、模型广场按 SDK 字段渲染；聊天面板模型选择统一为请求级语义。
- **Rationale**：平台是 SDK 调用方而非再实现；影子真源与会话级模型配置会随 SDK 热更漂移，且 `agent_id` 别名会造成身份歧义。原平台合理产品能力应保留，但必须改挂到 SDK 真源或平台自有能力上。
- **Alternatives**：为旧字段逐条加兼容映射——补丁式双真源，否决；删除全部原平台产品能力——造成功能倒退，否决。

## 任务推进

任务逐条列在 `tasks.md`。进度以勾选状态为准；未勾选项 MUST NOT 视为完成。

## 风险与缓解

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| 真实 whl 未放入 `wheels/` 或未配置私有源 | 镜像构建不可验收 | 容器启动门禁；不得用 mock 依赖替代 |
| 控制台旧 API 未完成适配 | 前端只能展示静态页面 | 先完成 `/agent/*`、`/chat/*`、`/sessions/*` 兼容层 |
| `SUPERVISOR` / `GRAPH` 未预装配 | 编排实例创建失败 | 后端预装配主控或图，自有前端可展示 |
| 管理态 6 表被手改 | 升级后结构冲突 | 平台 API 禁改管理态表，只读由框架管理 |
| 同输入回放差异未闭环 | 割接质量不可控 | 回放门禁，差异清单闭环后才进入双跑 |
| mock 只在宿主机 127.0.0.1 监听 | 容器内 FAQ/ELLM 链路仍不通 | compose profile 内监听 0.0.0.0，URL 用 service 名 |
| C 档能力逐项悬空 | 功能倒退或范围失控 | D13–D16 已逐项定性，保留项进任务、放弃项进 Non-Goals |
| 把前端演示当原平台能力 | 虚假「看齐」与错误验收 | D19 逐项标注后端证据，无依据项进任务 57 单独决策 |
| AG-UI 与场景事件语义冲突 | 深度研究前端无法消费事件流 | D20 由平台映射，不改 whl、不开放场景自定义事件 |
| deer-flow 协议与平台不兼容 | 误当底座会破坏 AG-UI 与身份口径 | D21 限定为算法参考/外部服务，任务 59–63 评估后再接 |
| 场景后端重复建设平台能力 | A/B 档能力残缺、多场景不一致 | D25 按 A/B/C 分档演进，A 档删透传、B 档平台补、C 档做插件 |
| 前端直连平台丢失场景语义 | 状态机/报告版本退化为浏览器内存 | D25 先补 B 档再插件化 C 档，不直接删后端 |
| 智能体配置原地覆盖丢历史 | 无法回滚到旧版本 | D26 平台侧版本表 + 导出包归档，不依赖 SDK 历史 |
| 多场景配置同名冲突 | 后者静默覆盖前者 | D26 共用单套配置 + 名字前缀，场景归属走平台注册表 |
| 平台 agent_code 与 SDK agent_code 混用 | 32 位内部 id 被误当业务键 | D27 平台统一 agent_code，SDK agent_code 单独持久化 |
| 多副本 JSON 存储不一致 | 绑定与版本跨进程丢失 | D27 三表 MySQL 事务 + OB_MYSQL_* 单库 |
| 行内基础设施未确认 | 生产切换受阻 | 切换清单经平台方确认，代码零改动 |

## 回滚

1. 保留旧 AgentScope 服务与数据快照，割接前不销毁。
2. 上游通过网关/配置开关切回旧接口契约；SDK 侧可切回 `CONFIG_SOURCE=file` 或旧配置基线。
3. 新服务产生的数据按时间窗口处理，避免污染旧库。
4. 回滚后执行最小闭环用例（装配、会话、SSE、身份）验证。

## Open Questions

1. `bocomagent-1.3.1` whl 的私有源地址由谁提供（本地 `wheels/` 已有制品）。
2. 行内基础设施（OceanBase/GUWP/ELLM/对象存储/记忆）切换的顺序与责任人。
3. 控制台旧 API 兼容层完成前，是否允许灰度只覆盖管理端只读页面。
