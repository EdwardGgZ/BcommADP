# 实施任务清单（SDK 集成基线）

> 进度以本文件勾选状态为准。旧版按周次/阶段划分的任务已废弃，当前按 SDK 集成平台逐条列出任务。
> 角色分工：A＝SDK 与基础设施，B＝平台服务与上游契约，C＝配置/场景/前端与测试。
> 当前基线：干净 `main`，单一首次提交；SDK 通过 whl 消费；SDK starter 运行资产进入 `runtime/`。

## 任务清单

- [x] 01 A 重建仓库基线：清除 AgentScope 原平台源码与历史，只保留 SDK 集成平台代码，形成单一首次提交。验收：`git log --all` 只有一条提交，`main` 工作区干净。
- [x] 02 C 重写 `README.md` 与 `pyproject.toml`，明确平台定位、目录结构、依赖边界与启动方式。验收：第三方可按 README 理解项目与运行方式。
- [x] 03 A 复制 SDK starter 运行资产到 `runtime/`：agent_configs、micro_config、middlewares、models、plugins、tools。验收：容器入口 `runtime/main.py` 能装配 SDK app 与平台路由。
- [x] 04 A 增加 `Dockerfile`，安装冻结依赖并从 `runtime/main.py` 启动平台。验收：镜像构建命令存在，`docker build` 入口明确。
- [x] 05 A 增加 `docker-compose.yml`：MySQL 8.4.6、Redis 7.4、platform、console 四个服务，配置健康检查和数据卷。验收：`docker compose config` 通过。
- [x] 06 A 冻结 SDK 依赖与本地存储配置：`config/sdk-requirements.txt`、`config/local-storage.env`。验收：版本固定为 `bocomagent==1.1.4`、`agentscope==2.0.11`，库名固定为 `bocomagent`。
- [x] 07 C 建立平台集成单测骨架：标识映射、manage 客户端、Agent 服务、Skill/Tool 绑定、配置挂载、迁移、编排映射。验收：21 个单测通过。
- [x] 08 B 实现 `ManageClient` 与 `AgentService`：Agent 列表、创建、读取、更新、删除、复制；平台 `agent_id` 映射 SDK `agent_code`。验收：单测覆盖 CRUD、复制与字段映射。
- [x] 09 B 实现 `SkillService` / `ToolService`：技能与 MCP 工具列表、绑定、解绑、查询已绑定。验收：单测覆盖绑定路径与请求体。
- [x] 10 C 恢复原架构通用控制台前端到 `web/`，增加前端容器与 nginx `/api` 代理，支持 SSE 长连接。验收：compose 中包含 `console` 服务，访问 `http://localhost:3000`。
- [x] 11 全体 完成平台关键口径确认：Agent 模板/复制/市场/专用工厂必要；对外 `agent_id` 映射 SDK `agent_code`；两端都有管理端；管理端 UI 大致保留原架构；管理端不走 GUWP。验收：`docs/03-迁移开发待讨论事项.md` 已无待定项。
- [ ] 12 B 控制台 API 兼容层：将旧 `/agent/*`、`/chat/*`、`/sessions/*` 调用适配到 SDK manage API 与平台路由。验收：控制台 Agent 列表、新建、编辑、复制、删除可操作。
- [ ] 13 A 管理端独立鉴权落地：内网网关 + 独立运营账号 token，对应 `X-Admin-Token`；不接 GUWP。验收：无 token 访问 `/api/manage/*` 被拒绝。
- [ ] 14 B Agent 模板、市场、专用工厂产品化：业务侧自建表 + manage CRUD；工厂工具用普通 Agent + `@tool` 实现。验收：模板列表、从模板创建、发布审批、对话式创建可演示。
- [x] 15 A 实现配置挂载层：`ConfigMountPlan`、渲染器、安装器；生成 `agents.yml`、`skills.yml`、`middlewares.yml`、`remote_expose.yml` 与 `.env.bocomadp`。验收：单测覆盖字段映射、文件写入与幂等。
- [x] 16 B 实现存量 Agent 迁移模块与 CLI：旧 JSON 导出转 SDK 配置目录与 manage 创建载荷。验收：单测覆盖构建载荷与端到端输出。
- [x] 17 C 实现编排映射服务：workflow 交接关系 target 校验；链式映射 `PIPELINE_SEQUENTIAL`，分支映射 `GRAPH`，free_handoff 映射 `SUPERVISOR`/`MSGHUB`。验收：单测覆盖线性、分支、自由交接与非法 target。
- [x] 18 全体 确认编排边界：`SUPERVISOR`/`GRAPH` 后端可用，不因调试 UI 隐藏而降级；debate 本期不做；SDK 作为执行底座，不强制业务语义 SDK 化。验收：`docs/03-迁移开发待讨论事项.md` 第 12 条已记录。
- [ ] 19 C 同输入回放验收：Agent 回复、工具调用序列、事件序列与权限行为对齐。验收：核心场景回放通过，差异清单闭环。
- [ ] 20 C RAG / FAQ / 召回恢复：`mock_faq` 短路、`ENTITY_RECALL_PROVIDER` 类路径插件、命中率与延迟基线。验收：召回场景满足迁移前基线。
- [ ] 21 A 工作区、记忆与权限端到端验证：Agent 级 memory 开关、local tools 恒可用、MCP/企业工具走 `tool_permission`。验收：跨用户不可见，权限拒绝与放行行为正确。
- [x] 22 C 前端 nginx 代理 `/api` 到平台容器，配置 SSE 长连接头与超时。验收：`web/nginx.conf` 与 compose 已落地，`docker compose config` 通过。
- [ ] 23 B 场景前端调用契约落地：建会话显式传 `agent_id`，发消息与流订阅按 SDK `/api/sessions/{id}/messages` + `/stream`。验收：全链路问答、中断、续跑可用。
- [ ] 24 B AG-UI 事件、HITL confirm、错误码映射对外兼容。验收：文本、工具、确认卡片、错误四类事件展示正确。
- [ ] 25 A GUWP 身份接入业务 API：唯一身份源，旧身份头禁止；`/auth/me` 与用户字段映射。验收：无凭证 401，微应用 SDK 缺失时 HTTP 直连可降级。
- [ ] 26 C 控制台与场景前端端到端联调：控制台通过 compose 访问平台，场景前端按自己的 API 消费方接入。验收：两端可完成建会话、发消息、读 SSE。
- [ ] 27 A 真实 whl 安装与容器首次启动验收：将 `bocomagent-1.1.4*.whl` 放入 `wheels/`，执行 `docker compose up -d --build`，检查 `/api/manage/health`。验收：四个服务全部 healthy。
- [ ] 28 C CI 冒烟：把 21 个单测和 compose config 纳入 CI。验收：CI 可重复执行并定位 capability。
- [ ] 29 B 影子流量双跑：新旧服务同请求对比事件序列与最终回复。验收：差异清单闭环。
- [ ] 30 A 灰度与回滚演练：用户分批、配置热更/重启窗口、切回 file 模式。验收：RTO 内完成，无 P0/P1。
- [ ] 31 A 行内基础设施切换清单：`.env.{sit,uat,prd}` 中 OceanBase/Redis/GUWP/ELLM/OSS/记忆地址与凭据。验收：代码零改动，清单经平台方确认。
- [ ] 32 全体 OpenSpec 校验与归档。验收：`openspec validate --strict` 通过，`openspec archive` 完成，主规格更新。

## 关键阻塞

- 12：控制台旧 API 适配完成前，前端只能展示静态页面，不能完整操作平台。
- 19：同输入回放未通过前，不进入割接。
- 27：真实 whl 未放入 `wheels/` 或未配置私有源前，容器镜像构建不可验收。
- 32：所有验收项完成后才能归档。
