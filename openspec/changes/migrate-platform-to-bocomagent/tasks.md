# 实施任务清单（SDK 集成基线）

> 进度以本文件勾选状态为准。旧格式任务已废弃，当前按 SDK 集成平台逐条列出任务。
> 角色分工：A＝SDK 与基础设施，B＝平台服务与上游契约，C＝配置/场景/前端与测试。
> 当前基线：干净 `main`，单一首次提交；SDK 通过 whl 消费；SDK starter 运行资产进入 `runtime/`。
> 能力覆盖三档与取舍依据见 `design.md` D12–D18：A 档复用 SDK、B 档平台封装增强、C 档逐项保留或放弃。

## 任务清单

- [x] 01 A 重建仓库基线：清除 AgentScope 原平台源码与历史，只保留 SDK 集成平台代码，形成单一首次提交。验收：`git log --all` 只有一条提交，`main` 工作区干净。
- [x] 02 C 重写 `README.md` 与 `pyproject.toml`，明确平台定位、目录结构、依赖边界与启动方式。验收：第三方可按 README 理解项目与运行方式。
- [x] 03 A 复制 SDK starter 运行资产到 `runtime/`：agent_configs、micro_config、middlewares、models、plugins、tools。验收：容器入口 `runtime/main.py` 能装配 SDK app 与平台路由。
- [x] 04 A 增加 `Dockerfile`，安装冻结依赖并从 `runtime/main.py` 启动平台。验收：镜像构建命令存在，`docker build` 入口明确。
- [x] 05 A 增加 `docker-compose.yml`：MySQL 8.4.6、Redis 7.4、platform、console 四个服务，配置健康检查和数据卷。验收：`docker compose config` 通过。
- [x] 06 A 冻结 SDK 依赖与本地存储配置：`config/sdk-requirements.txt`、`config/local-storage.env`。验收：版本固定为 `bocomagent==1.3.1`、`agentscope==2.0.11`，库名固定为 `bocomagent`。
- [x] 07 C 建立平台集成单测骨架：标识映射、manage 客户端、Agent 服务、Skill/Tool 绑定、配置挂载、迁移、编排映射。验收：21 个单测通过。
- [x] 08 B 实现 `ManageClient` 与 `AgentService`：Agent 列表、创建、读取、更新、删除、复制；平台 `agent_code` 映射 SDK `agent_code`。验收：单测覆盖 CRUD、复制与字段映射。
- [x] 09 B 实现 `SkillService` / `ToolService`：技能与 MCP 工具列表、绑定、解绑、查询已绑定。验收：单测覆盖绑定路径与请求体。
- [x] 10 C 恢复原架构通用控制台前端到 `web/`，增加前端容器与 nginx `/api` 代理，支持 SSE 长连接。验收：compose 中包含 `console` 服务，访问 `http://localhost:3000`。
- [x] 11 全体 完成平台关键口径确认：Agent 模板/复制/市场/专用工厂必要；对外 `agent_code` 映射 SDK `agent_code`；两端都有管理端；管理端 UI 大致保留原架构；管理端不走 GUWP。验收：`docs/03-迁移开发待讨论事项.md` 已无待定项。
- [ ] 12 B 控制台旧 API 全量兼容层：将旧 `/agent/*`、`/chat/*`、`/sessions/*` 以及 `/schedule/*`、`/credential/*`、`/knowledge_bases/*`、`/hub/*`、`/files/*`、`/workspace/*`、`/model/*` 逐项标注「适配 / 放弃 / 由 SDK 原生路由承接」，再实现需适配项。验收：控制台 Agent 列表、新建、编辑、复制、删除可操作，其余页面有明确处置结论。
- [ ] 13 A 管理端独立鉴权落地：内网网关 + 独立运营账号 token，对应 `X-Admin-Token`；不接 GUWP。验收：无 token 访问 `/api/manage/*` 被拒绝。
- [ ] 14 B Agent 模板、市场、专用工厂产品化：业务侧自建表 + manage CRUD；工厂工具用普通 Agent + `@tool` 实现；Agent 复制基于 SDK `/agents/export`、`/agents/import` 封装产品化语义。验收：模板列表、从模板创建、发布审批、对话式创建、复制可演示。
- [x] 15 A 实现配置挂载层：`ConfigMountPlan`、渲染器、安装器；生成 `agents.yml`、`skills.yml`、`middlewares.yml`、`remote_expose.yml` 与 `.env.bocomadp`。验收：单测覆盖字段映射、文件写入与幂等。
- [x] 16 B 实现存量 Agent 迁移模块与 CLI：旧 JSON 导出转 SDK 配置目录与 manage 创建载荷。验收：单测覆盖构建载荷与端到端输出。
- [x] 17 C 实现平台编排适配服务：以 SDK `intent_node` + `intent_skill_mapping` 为唯一真源，不新增编排表；支持 7 种可配置模式 CRUD、参与方/主控存在性校验、`max_rounds` 限制与引用删除 409；旧 `team` 模块、表、路由删除且无兼容层。验收：单测覆盖创建/更新/删除/模式校验/预装配模式拒绝/引用保护。
- [x] 18 全体 确认编排边界：`ROUTING`/`PIPELINE_SEQUENTIAL`/`PIPELINE_PARALLEL`/`PIPELINE_LOOP`/`MSGHUB`/`DEBATE`/`TODO_LIST` 为可配置执行模式；`SINGLE_AGENT` 为单智能体；`SUPERVISOR`/`GRAPH` 需启动期预装配、平台拒绝配置化创建；旧专家团/团队概念移除。验收：`docs/03-迁移开发待讨论事项.md` 第 12 条与 `design.md` D9 已更新。
- [ ] 19 C 同输入回放验收：Agent 回复、工具调用序列、事件序列与权限行为对齐。验收：核心场景回放通过，差异清单闭环。
- [ ] 20 C RAG / FAQ / 召回恢复：`mock_faq` 短路、`ENTITY_RECALL_PROVIDER` 类路径插件与 `custom_recall` 目录资产恢复、命中率与延迟基线；区分外部 FAQ 地址 / 本地短路 / 不可用降级三种模式。验收：召回场景满足迁移前基线。
- [ ] 21 A 工作区、记忆与权限端到端验证：Agent 级 memory 开关、local tools 恒可用、MCP/企业工具走 `tool_permission`，含总开关启用与关闭回滚；确认 workspace 隔离策略取值与 PER_AGENT 共享边界。验收：跨用户不可见，权限拒绝与放行行为正确。
- [x] 22 C 前端 nginx 代理 `/api` 到平台容器，配置 SSE 长连接头与超时。验收：`web/nginx.conf` 与 compose 已落地，`docker compose config` 通过。
- [ ] 23 B 场景前端调用契约落地：建会话显式传 `agent_code`，发消息与流订阅按 SDK `/api/sessions/{id}/messages` + `/stream`；对 `custom_params` 请求级透传做出做/不做决策。验收：全链路问答、中断、续跑可用，决策已记录。
- [ ] 24 B AG-UI 事件、HITL confirm、错误码映射对外兼容，含 HITL 策略文件真源、超时与 on-timeout 结论、pending 存储配置。验收：文本、工具、确认卡片、错误四类事件展示正确。
- [ ] 25 A GUWP 身份接入业务 API：唯一身份源，旧身份头禁止；`/auth/me` 与用户字段映射。验收：无凭证 401，微应用 SDK 缺失时 HTTP 直连可降级。
- [ ] 26 C 控制台与场景前端端到端联调：控制台通过 compose 访问平台，场景前端按自己的 API 消费方接入。验收：两端可完成建会话、发消息、读 SSE。
- [ ] 27 A 真实 whl 安装与容器首次启动验收：将 `bocomagent-1.3.1*.whl` 放入 `wheels/`，执行 `docker compose up -d --build`，检查 `/api/manage/health`。验收：四个服务全部 healthy。
- [ ] 28 C CI 冒烟：把 21 个单测、`docker compose config`、四服务 healthcheck 轮询、前端 `lint`/`build` 与 basedpyright 纳入 CI。验收：CI 可重复执行并定位 capability。
- [ ] 29 B 影子流量双跑：新旧服务同请求对比事件序列与最终回复。验收：差异清单闭环。
- [ ] 30 A 灰度与回滚演练：用户分批、配置热更/重启窗口、切回 file 模式。验收：RTO 内完成，无 P0/P1。
- [ ] 31 A 行内基础设施切换清单：`.env.{sit,uat,prd}` 中 OceanBase/Redis/GUWP/ELLM/OSS/记忆地址与凭据；纳入 HITL 存储切换与 DDL/记忆 SQL 的 DBA 审批材料。验收：代码零改动，清单经平台方确认。
- [ ] 32 全体 OpenSpec 校验与归档。验收：`openspec validate --strict` 通过，`openspec archive` 完成，主规格更新。

## 能力覆盖补录（C 档保留项与漏项）

- [x] 33 A 实现 `patch_toolkit()` 共享启动自检：先 `patch_toolkit()`，再断言 `agent_factories > 0`，失败以非零退出；标准入口 `runtime/main.py` 与自定义入口复用同一函数。验收：自检在两种入口均可触发且失败路径可验证。
- [x] 34 A 本地 mock 进程接入：复制 SDK mock 资产到 `deploy/mock/`，由 `start.sh` 本地按需启停 FAQ/ELLM/GUWP/SkillHub/Jiaoxin-MCP/Memory，不纳入 compose 编排。验收：`./start.sh --all` 可独立起停，mock 不作为四服务启动前提。
- [ ] 35 B 跨实例调用契约落地：复用 SDK `/agents/invoke`、`/agents/discovery` 与 `remote_expose.yml` 白名单，明确暴露名单审批与 `allow_hitl_bypass` 授权口径。验收：白名单为空时不可见，命中 bypass 需服务方授权与调用方声明同时成立。
- [ ] 36 B 平台级 token 预算与用量统计：按 `agent_code` 统计、`scenario_id` 作为标签维度，提供预算护栏与查询接口。验收：一次问答的 token 消耗可按两个维度查询并触发预算告警。
- [ ] 37 B 统一管理端审计查询：汇总 manage 操作人列与 HITL 审计表，提供查询接口。验收：可按时间、操作人、Agent 检索审计记录。
- [ ] 38 B 定时调度 schedule 平台侧自建：业务侧表 + 管理端 CRUD + 执行器，与 SDK webhook 回调区分。验收：可创建、启停、查看一次定时任务的运行记录。
- [ ] 39 B 知识库管理与文档召回闭环：在任务 20 的 FAQ/召回基线上补 `/knowledge_bases/*` 管理契约与 `/documents/by-url` 图片 URL 上传端点。验收：知识库列表、文档上传、召回可演示。
- [ ] 40 B 凭证管理落地：评估 SDK `credential_model_router` 挂载可行性，不可行则平台侧自建；密钥不落库。验收：凭证列表与更新可操作，密钥不明文出现在日志与响应。
- [ ] 41 B 模型管理与配置一致性：复用 SDK `/models` 与 `model-items`，启动前校验 `.env` 的 `ELLM_MODEL` 与模型卡 `status` 一致。验收：指向 inactive 模型卡时启动失败并给出明确错误。
- [ ] 42 A OTel trace 与 BizLogger 验收：模型与工具 span 串联同一 trace_id，`X-Trace-Id` 透传。验收：灰度与回放阶段可凭 trace_id 拉取完整链路。
- [ ] 43 C 代码级扩展点映射表：产出 `tools/custom/`、`middlewares/custom/`、`mcp/custom/` 到 SDK `CUSTOM_TOOLS_DIR`、`middlewares.yml`、`StartupStep`、类路径插件的映射清单。验收：文档落地且配置真源检查引用该表。
- [ ] 44 C 会话标题生成器插件验收：启用 `SESSION_TITLE_PROVIDER_FILE`，验证超时与降级到框架默认生成器。验收：自定义标题生成、超时降级路径均可复现。
- [ ] 45 C 模型连通性验证脚本：用 `scripts/model_examples/run_tests.py` 作为手工门禁，覆盖模型切换与 ELLM 地址变更。验收：脚本可 `--list` 并输出非零失败码，不纳入 CI 主门禁。
- [x] 46 全体 明确放弃项登记：TTS、IM 渠道 Channel、图片理解/OCR、真实微应用通道联调、用户级记忆灰度、原 A2A 协议在 `design.md` Non-Goals 中逐项确认；`DEBATE` 已由 SDK 支持并纳入可配置模式，不列入放弃项。验收：无任务再隐含这些能力。

## 场景适配框架（平台通用，框架层）

> 框架层 MUST NOT 含任何具体场景的路径、事件名、状态字段或业务枚举。深度研究仅作为第一个场景实现示例，其契约写在场景实现层。

- [x] 47 A 建立 `src/bocomadp/scenarios/` 通用框架：registry（按 `scene_code` 注册/发现/挂载）、contracts（场景适配器协议：固定 `agent_code`、事件映射、任务状态机、APIRouter）、identity（GUWP → 场景用户字段映射）。验收：框架不含 `research`/`plan`/`step` 等场景词，可注册两个以上假场景并按前缀挂载。
- [ ] 48 A 实现通用事件映射机制 `event_map.py`：以配置化映射表把 SDK AG-UI 事件转换为场景声明的事件类型，保留 `id:` 与 `Last-Event-ID` 重放；映射规则由场景提供，框架不内置事件名。验收：换一份场景映射表即可产出另一套事件，无需改框架代码。
- [ ] 49 A 实现通用任务状态机抽象 `task_state.py`：提供建任务/确认/执行/追问/取消/重试的状态接口与存储协议，具体状态字段由场景声明。验收：两个场景可用不同状态字段复用同一抽象，`routers/` 与 `services/` 不含场景业务。

## 深度研究场景实现（示例场景，场景仓库）

> 场景前后端同仓放在 `/home/zhenggong/Bocomm_DeepResearch`：前端在既有 `src/`，后端 `backend/` 当前作为过渡兼容层，通过 HTTP 调用平台框架与 SDK 会话接口。按 `design.md` D25 分档演进：A 档（平台已有，删场景透传）、B 档（通用缺口，平台统一建设）、C 档（场景特有，做插件）。场景实现 MUST NOT 写进平台框架层。

### 当前实现（过渡兼容层）

> 以下为已落地的过渡实现：A 档透传与 C 档骨架都暂放场景仓库，待任务 69–72 演进后按档归属调整。按原平台能力证据分「看齐原平台」与「场景新增」两类。

- [x] 50 B 场景后端骨架：在 `/home/zhenggong/Bocomm_DeepResearch/backend/` 建立独立 FastAPI 服务，声明 `scene_code=deep_research`、从平台申请并持有固定 `agent_code`、实现事件映射表与任务状态字段；前端只传固定 `agent_code`，Agent 的 systemPrompt/skills/tools/memory 保持在 SDK 配置真源。验收：场景后端可独立启动与部署，平台框架层无深度研究专用代码。
- [x] 51 B 深度研究事件映射表：在场景后端声明 AG-UI → `plan`/`step`/`section`/`progress`/`done`/`error`/`ping` 的映射，复用任务 48 的通用机制；不开放场景自定义事件为平台协议。验收：两类事件可按序对应，重放可用，映射表在场景后端内。
- [x] 52 B 深度研究任务状态机：在场景后端实现「建任务 → 确认计划 → 执行 → 追问 → 取消/重试」，映射 `/api/v1/research/tasks/*`，复用任务 49 的抽象；完整状态机属场景新增。验收：P0 主链路可走通，状态与前端契约一致。
- [ ] 53 B 运营报表看板（看齐原平台）：迁移 `bocomadp/routers/agent_report.py` 的 `/overview`、`/daily` 与 `agent_report_service.py` 的 KPI/趋势/用户统计口径，对外提供 `/api/v1/monitor/*`。验收：KPI 字段与趋势口径对齐原平台 `agent_report_service.py:279-290,394-401`。
- [ ] 54 B 用量与会话统计（看齐原平台）：迁移 `bocomadp/routers/session_usage.py` 的 token 用量、会话分页、用户使用过的智能体清单；与任务 36 的 `agent_code + scenario_id` 预算维度合并。验收：可按用户/Agent 查询用量并关联预算告警。
- [ ] 55 B 知识库与文档引用（看齐原平台）：在任务 39 基础上对齐原平台 `/knowledge_bases` 管理、`agent_cross_search_config`、`agent_cross_search_refs` 与前端 `/api/v1/library/*`。验收：知识库列表、文档上传、跨知识搜索配置与引用可演示。
- [ ] 56 B 文档上传解析（看齐原平台）：迁移 `bocomadp/uploads/file_conversion.py` 的 PDF/Word/PPT/Excel/HTML → Markdown 能力，复用于 `/api/v1/files` 与报告附件。验收：多格式文档可解析为 Markdown；不实现成果模板实体。
- [ ] 57 B 产物打包下载（看齐原平台）：迁移 `bocomadp/routers/oss_download.py` 的产出文件打包与签名 URL 能力，承接前端 `/api/v1/exports/{id}`。验收：工作区产物可打包下载；异步导出任务模型属场景新增，单独标注。
- [x] 58 B 审批人角色管理（看齐原平台）：迁移 `bocomadp/role_store.py` 与 `routers/market.py` 的单一 reviewer 角色白名单 CRUD 与 `/my-role`。验收：审批人增删查可用；通用管理员权限配置无原平台依据，不纳入本期。
- [ ] 59 B 用户身份映射：前端 README 约定 `Bearer <token>`/Cookie、响应 `{code,message,data}`，平台以 GUWP 为唯一身份源；复用任务 47 的 identity 能力，把 SDK `/auth/me` 的 `{userId,loginName,skillUserId}` 映射为前端 `{id,name,account,permissions[]}`。验收：无凭证 401，字段映射一致；禁止回退旧身份头，映射逻辑在场景层。
- [ ] 60 C 场景新增业务实体：报告管理（列表/正文/版本/导出/分享/归档）、成果模板、数据源启停、通知公告、用户偏好后端、通用管理员权限配置——原平台均无对应后端，按场景需要逐项决定自建或放弃，不得标注为「看齐原平台」。验收：每项有明确结论；若自建则拆出独立任务并含表结构与接口契约。
- [ ] 61 B 场景端到端验收：深度研究前端通过 compose 访问平台，用固定 `agent_code` 完成建任务、读映射后 SSE、确认计划、取消/重试、知识库引用与监控看板查看；再注册第二个最小场景验证框架层不改动。验收：前端演示数据层被真实接口替换，`src/data.js` 不再作为业务数据来源，新增场景无需改框架。

## deer-flow 研究引擎参考（`/home/zhenggong/deer-flow`）

> deer-flow 是 FastAPI + LangGraph 的深度研究后端（已适配 ELLM/GUWP/Bocom 搜索/MinIO/PostgreSQL），**不是**前端 `/api/v1` 契约的直接实现，也不符合 D19/D20 的平台内部协议。定位为「算法引擎参考 / 外部服务」，不作为 BocomADP 平台底座，不并入默认 compose。

- [ ] 62 C deer-flow 能力盘点登记：把 LangGraph 多角色（coordinator/planner/researcher/reporter 等，`src/graph/builder.py:115-143`）、计划中断恢复（`src/graph/nodes/deep_research/planner.py:268-270`）、搜索工具链（`src/tools/bocom_search.py` 等）、报告持久化（`SQL/002_create_reports_table.sql`）列为参考资产。验收：参考清单落地，明确哪些只借鉴算法、哪些可复用代码。
- [ ] 63 A deer-flow 集成形态决策：确认作为独立 compose project/profile，使用独立 PostgreSQL/MinIO 与网络，禁止并入默认四服务（端口 8000/5432/9000 与平台冲突，见 `deer-flow/docker-compose.uat.yml:1-145`）。验收：集成方案文档化，默认 `docker compose up` 不受影响。
- [ ] 64 B deer-flow 协议适配评估：其 SSE 为 `message_chunk`/`tool_calls`/`interrupt`/`phase_progress` 等且无 `id:`/`Last-Event-ID`（`src/server/app.py:1679`、`docs/API_REFERENCE.md:97-104`），与任务 48 的通用事件映射、任务 49 的通用状态机抽象不兼容；确定由场景层转换还是重写研究引擎。验收：决策记录包含事件、状态、取消、重放四项对照。
- [ ] 65 B deer-flow 身份与配置改造：其 `X-User-Info`/`guwpToken` 认证（`src/server/auth_middleware.py:4-12,239-291`）与分散配置（`conf.internal.yaml`、`src/config/agents.py`）不得直接沿用；若作为外部引擎，须由平台以 GUWP 映射后的合规上下文调用，Agent/模型真源保持在 SDK。验收：无旧身份头透传，Agent 配置真源唯一。
- [ ] 66 B deer-flow 报告与看板参考迁移：其 `/api/reports/*`（`src/server/report_history_router.py:126-299`）与 `/api/dashboard/*`（`src/server/dashboard_router.py:27-98`）作为任务 53/54/60 的字段与状态参考，不直接迁移 DDL 到平台 MySQL 库。验收：字段映射表落地，报告状态与前端契约对齐。

## 场景智能体 ID 申请（平台新增，非看齐原平台）

- [x] 67 B 按业务场景申请并绑定智能体 ID：场景注册时声明业务 `scene_code`，平台调用 SDK `POST /api/manage/agents` 创建专用智能体（后端生成 `agent_code`），持久化「场景 → 固定 `agent_code`」绑定；重复申请幂等。依据 D24：原平台无此机制，属平台新增。验收：场景注册可申请并固定 `agent_code`，重复申请不产生重复智能体，Agent 配置真源仍在 SDK。
- [x] 68 B 两类 scene_code 语义隔离：统一场景码（场景标识与绑定）与 ELLM 场景码（申请 API key）分开配置，场景注册使用统一场景码并映射独立 ELLM 场景码。验收：配置与文档明确区分；可支持多场景共用同一 ELLM 场景码，不误建绑定关系。

## 网关与场景插件演进（D25）

- [ ] 69 B 删除 A 档透传：场景后端的 `/me`、`/messages`、`/events`、`/cancel`、`/files` 等路由改为前端直接调用平台 `/auth/me`、`/api/sessions/{id}/messages`、`/stream`、`/stream/cancel` 与 upload/view；平台侧暴露统一 `/api/v1` 网关前缀。验收：场景后端不再代理这些路由，平台网关可直接完成身份、会话、消息、SSE 与上传下载闭环。
- [ ] 70 A 平台补 B 档通用缺口：会话-附件显式绑定、执行轨迹/process 时间线、报告导出任务抽象、通知中心、用户偏好、监控 KPI 与用户权限管理、统一响应/错误码/分页/限流。验收：两个以上场景可复用同一套接口，不再各写残缺版；`monitor/overview` 达到 README 5.9 的 7 项 KPI。
- [ ] 71 B C 档插件化：把研究任务状态机、计划确认、研究配置 schema、模板章节结构、数据源启停策略、报告领域模型与版本/引用、AG-UI → 研究事件映射抽成可注册场景插件，平台网关按 `sceneCode` 加载；轻量场景后端仅保留过渡兼容。验收：新增场景只提供插件与配置，不改平台框架；深度研究 C 档语义完整保留。
- [ ] 72 C 前端收敛到单一网关：前端只对接平台 `/api/v1`，不再配置 `DR_PLATFORM_BASE_URL` 或维护 `PlatformClient` 逻辑；逐步下线场景后端。验收：前端 API 客户端无平台直连地址配置，两个场景共用同一网关入口，场景后端可作为过渡层保留但最终下线。

## 智能体版本与配置组织（D26）

- [x] 73 A 建立平台侧 `agent_version` 版本表：字段 `agent_code / version_no / payload_json / published / created_at / scene_code`，版本号按 `vYYYYMMDD.N` 由平台生成（同日同 agent 递增、跨日重置），禁止调用方传入。验收：创建/更新自动生成版本，同日多次更新序号递增，跨日从 1 起，唯一约束生效。
- [x] 74 A 版本快照归档：每次创建/更新用 SDK `POST /api/manage/agents/export` 导出含 skills/tools 绑定的完整包，按版本号归档；SDK `agent_config.version` 顺带写入版本号但不作真源。验收：任一历史版本可还原完整配置，导出包与版本表记录一一对应。
- [x] 75 B 场景版本绑定与切换：在场景注册表增加 `version_no`，按 `(scene_code, agent_code) → version_no` 找到目标快照，通过 manage profile API 写回归档载荷；database 模式依赖 Redis 广播热更，不重启进程。验收：切换到历史版本后目标 agent 使用旧配置，同场景其他 agent 与其他场景不受影响，无需重启。细化见任务 84–86。
- [x] 76 B 单套配置组织与命名约定：所有场景 Agent 共用 `BAGENT_CONFIG_DIR/agents.yml`，按 `<scene>_<name>` 前缀规避同名覆盖；明确禁止用 `agent_code` 后缀承载版本。验收：两个场景的 Agent 在同一 `agents.yml` 中共存不冲突，`remote_expose` 白名单不含版本后缀产生的冗余 Agent。

## 身份模型与生产存储（D27）

- [x] 77 A 平台统一 agent_code 身份：对外主键改为 `agent_code`，与 SDK 同名同义；SDK 32 位标识 `sdk_agent_id` 单独持久化到 `platform_agent_identity.sdk_agent_id`，平台取消 `agent_id` 兼容别名。验收：32 位内部标识不再被误当 agent_code，平台 API 仅返回 agent_code。
- [x] 78 A 生产事务存储：新增 `platform_agent_identity` / `platform_scene_binding` / `platform_agent_version` 三表，身份/绑定/版本同事务提交；生产默认 MySQL（`OB_MYSQL_*`），测试用内存实现，接口统一为 `PlatformRepository`。验收：三表 DDL 幂等，场景创建与版本切换在同一事务内完成，本地无 MySQL 时单测可全绿。
- [x] 79 A 幂等创建与身份回读：场景智能体缺省 `agent_code` 按 `<scene>_<name>` 生成，SDK 409 时回读 SDK 真实身份而非臆造。验收：并发创建复用同一 agent_code，SDK 32 位 agent_code 正确落库。
- [x] 80 A 版本记录接入真实更新链路：场景码取智能体绑定的 ELLM 凭证 `scene_code`；创建即记首版本（`only_if_empty` 供存量兜底），之后每次配置更新经平台 `POST /platform/agents/{agent_code}/version/record` 追加版本；未绑定凭证时归无归属作用域 `unscoped` 并照常记录。验收：创建即产生带完整导出包的首版本，配置更新追加新版本且同日序号递增，无归属 agent 版本归属 `unscoped`。
- [x] 81 A 历史版本切换走 manage profile 写回：从归档包取目标 agent 条目还原为 profile 载荷，经 `PUT /api/manage/agents/{agent_code}/profile` 写回并更新绑定；不使用 SDK 包导入（同 `agent_code` 会被 skipped）。验收：切回旧版后 SDK 配置实际还原（含描述/skills/tools），其他场景不受影响，进程不重启。
- [x] 82 B 场景版本列表聚合：同一 ELLM 场景码下所有 `agent_code` 的版本统一按创建时间返回，`current` 返回完整绑定记录。验收：同场景两个 agent 各有版本时列表显示全部，当前版本正确标注。
- [x] 83 B 前端版本列表与切换入口：智能体编辑页「其他设置」展示当前场景码的历史版本，非当前版本提供切换按钮，切换后刷新列表与当前标记；配置更新链路自动触发版本记录。验收：编辑器打开即看到历史版本，切换后当前标记更新，浏览器控制台无报错，前端构建通过。
- [x] 84 A 场景绑定复合主键：`platform_scene_binding` 主键为 `(scene_code, agent_code)`，一场景允许多 agent 各自一条绑定；表结构以 DDL 为唯一真源，初始化只做幂等建表、不做列重命名与主键重建等运行期迁移；内存/MySQL 仓储与 `PlatformRepository` 契约同步。验收：同场景两 agent 各有独立绑定，初始化流程无 ALTER 迁移。
- [x] 85 A 按 agent 独立切换与幂等申请：场景版本切换只 upsert 目标 `(scene_code, agent_code)` 绑定行，不影响同场景其他 agent；场景申请幂等判定改为按 `(scene_code, agent_code)` 而非「场景已有任意绑定」；版本列表 `current` 返回绑定集合。验收：切换一个 agent 的版本后同场景其他 agent 当前版本不变，场景可继续申请第二个 agent 不被误判已存在。
- [x] 86 B 前端按 agent 标注当前版本：版本列表「使用中」标记与切换 loading 均按 `agent_code` 独立计算，同场景多个 agent 各有自己的当前版本，不互相覆盖。验收：同场景两 agent 分别处于不同版本时各自显示「使用中」，切换其一不影响另一标记，前端构建通过且浏览器无报错。
- [x] 87 A 无归属 agent 作用域：未绑定 ELLM 凭证的智能体归入保留场景码 `unscoped`，创建与更新照常记录版本；任意场景可绑定其版本，切换只新增目标场景绑定行、不改写版本归属。验收：无场景 agent 创建即有 `unscoped` 版本，切到业务场景后该场景版本列表同时含自身与无归属版本，原版本仍可被其他场景绑定。
- [x] 89 A agent_code 生成入口唯一：新增 `POST /platform/agents` 与 `POST /platform/agents/{source}/copy`，未显式给码时由平台按 `<scene>_<slug>` 生成（无 ASCII 名称退回随机后缀），前端不再生成 UUID；生成冲突按 SDK 409 重试。验收：ASCII 名称生成 `<scene>_<name>`，中文名称生成 `<scene>_<随机后缀>`，复制同样生成，显式传入的 code 原样使用。
- [x] 88 B 版本组合标识 `agent_code@version_no`：版本列表统一返回 `version_display`，前端「其他设置」按组合标识展示版本。验收：版本列表显示 `agent_code@version_no`，存储主键仍为 `(agent_code, version_no)`，浏览器无报错。
- [x] 90 A 选填 `agent_code` 与唯一性校验：创建/复制弹窗新增「智能体标识（选填）」，前端按平台正则先行校验并调 `GET /platform/agents/availability` 做占用检查，接口异常时放行；后端创建/复制显式给码时先做格式校验（非法 400），SDK 判定重复时返回 409 并带冲突标识。验收：重复标识在弹窗内提示「该智能体标识已被占用，请更换」，留空创建由平台生成 code 并跳转编辑器，显式重复创建返回 409。

- [x] 91 A 市场发布审核与审批人链路（对齐原平台）：发布仅 owner 可提交且四项档案必填；提交进入 `publish/pending` 并隐藏市场；reviewer 通过后上架、驳回必填理由；市场默认仅展示 `published`；`GET /platform/agents` 回传发布状态与档案；已上架删除走 `delete/pending` 审批，通过后真删并清理平台记录；审批人名单落 `platform_reviewers`（种子 `admin`、末位保护），支持 `/my-role` 与 reviewer CRUD。验收：单测覆盖 owner/必填/审批/驳回/删除分流/角色 403，接口与浏览器实测通过。
- [x] 92 B 市场收录与多类型模板复用：「智能体市场」卡片仅 reviewer 可见「收录」，弹窗仅支持单个智能体（`agent`）与编排（`orchestration`）两类模板；单智能体模板拒绝被编排引用的成员，编排模板保存意图与成员基础配置快照（不含技能/工具绑定/凭证）；模板页「使用模板」复制到当前用户的无归属开发空间，编排模板生成新 `agent_code` 并重建意图映射与回滚；「智能体开发」按编排集合折叠成员、删除编排不删成员、引用成员删除返回 409；市场/模板/编排空列表返回 200 空集合且前端不报错。验收：后端单测与前端构建通过，OpenSpec 校验与浏览器空市场/模板/开发/编排编辑链路验证通过。

## SDK 意图编排与模板市场对齐（本轮增量）

- [x] 93 B 一句话创建工厂 `create_agent_app`：单智能体与 7 种可执行编排模式自动/显式选择，成员创建并记录首版本，编排写 SDK 意图与映射，失败逆序回滚；预装配模式与多余/缺失成员明确拒绝。验收：单测覆盖自动选择、单智能体、显式模式、拒绝预装配与失败回滚。
- [x] 94 B 市场与模板改为单智能体/编排两类：编排模板快照成员基础配置并重建映射，模板使用时生成新 `agent_code` 并记录首版本，失败回滚；MUST NOT 复制技能、工具绑定与凭证；修复单智能体模板卡片 `agent_codes` 返回值。验收：`tests/test_bocomadp_market.py` 覆盖收录、去重、拒绝、使用与回滚。
- [x] 95 C 前端开发/市场/模板/编排编辑对齐：移除专家团/团队/交接组件与 API；开发列表按编排集合折叠成员；新增编排创建与编辑器；市场与模板类型仅单个智能体/编排；修复空数据列表响应键不一致导致的误报错。验收：`npm run build` 通过，浏览器验证空市场、空模板、开发列表、编排编辑与单智能体编辑链路无报错。
- [x] 96 C 验证与规格同步：更新 `design.md` D9/D12/D13/D16/D28、提案、两份规格增量、任务清单与 `docs/03`；复跑后端单测与 `openspec validate --strict`。验收：后端全部单测通过，OpenSpec 严格校验通过。

## 配置链路向 SDK 对齐（本轮增量）

- [x] 97 B Agent 配置真源收敛：新增 SDK 配置策略适配器与 profile 门面，统一 `agent_code`/`agentCode`，删除 `platform_agent_configs`、`memory_config`、`knowledge_compat`、`agent_configs` 等影子链路与旧 memory 路由。验收：后端单测覆盖配置块白名单、字段映射与 profile 读写，`tests/test_sdk_boundary.py` 通过。
- [x] 98 C 前端配置链路对齐：技能/工具/知识库/模型广场按 SDK profile、manage 资源和模型卡字段渲染；知识绑定统一 `space_codes`；删除旧技能上传占位、AES Token 跳转、跨检索配置与重复弹窗。验收：`npm run build` 通过，前端无旧契约引用。
- [x] 99 C 会话模型链路对齐：四份聊天面板统一 `SessionCreate.title/agentCode` 与请求级 `model/enableThinking`，移除 session 级 `chat_model_config`、`credential_id/default001/default002` 写入，删除未被引用的 deerflow 面板副本。验收：前端构建通过，全局检索无旧字段。
- [x] 100 B 自定义技能上传补回：平台接收 `SKILL.md`/zip 并写入 SDK `manage/skills`，绑定走 profile；已上传技能列表改读 `/api/manage/skills`；前端技能弹窗接入上传入口。验收：`tests/test_bocomadp_skill_upload.py` 覆盖 zip 解析、SDK 写入与错误映射，后端全量单测通过。
- [x] 101 C 清理未接真源页面与规格同步：删除 `memoryStore`/`mcp` mock 页面及菜单，模型广场改用 SDK 模型卡字段；更新 `design.md` D29、规格增量与本清单。验收：后端 110 passed、前端构建通过、OpenSpec 严格校验通过。

## 关键阻塞

- 12：控制台旧 API 适配完成前，前端只能展示静态页面，不能完整操作平台。
- 19：同输入回放未通过前，不进入割接。
- 27：真实 whl 未放入 `wheels/` 或未配置私有源前，容器镜像构建不可验收。
- 32：所有验收项完成后才能归档。
- 47–49：场景适配框架未落地前，不得在框架层写深度研究的路由、事件或状态字段。
- 50/51/61：场景前端未固定 `agent_code`、事件映射未落地、第二场景未验证前，深度研究无法验收为可复用接入。
- 60：报告/模板/数据源/通知等原平台无依据，未完成逐项取舍前不得视为「看齐原平台」。
- 69–72：D25 网关与插件演进完成前，场景后端作为过渡兼容层保留，不得提前下线导致场景语义丢失。

## 本期明确放弃

- TTS、IM 渠道 Channel、图片理解/OCR、真实微应用通道联调、用户级记忆灰度、原平台自研 A2A 协议（由 SDK `/agents/invoke` + `remote_expose.yml` 替代）；`DEBATE` 已纳入可配置编排模式，不列入放弃项。依据见 `design.md` D15、D16。
