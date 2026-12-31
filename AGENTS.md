# BocomADP 工作约定

本目录是新工作目录，后续独立 git 仓库管理。用途：记录“基于 AgentScope 的平台集成框架迁移到 BocomAgentFramework SDK”的方案、规格与实施任务。SDK 基线固定为 `BocomAgentFramework` 的 tag `v1.3.5`（行内发行包 `bocom-euvd-bocomagent==1.3.5`，逻辑与 tag `v1.3.5` 一致、仅发行名不同；`agentscope==2.0.11`）；初期数据库与存储资源服务在本地部署接入，生产切换只改配置。SDK 升级时才需要回归适配层。

## 目录约定

```text
AGENTS.md                     本文件
docs/                         现状解读、迁移影响清单等背景材料
openspec/
  changes/<change-id>/        进行中的变更（提案/设计/任务/规格增量）
    proposal.md               为什么做、做什么、影响面
    design.md                 怎么做（技术决策、风险、回滚）
    tasks.md                  实施清单（勾选即进度）
    specs/<capability>/spec.md 规格增量：ADDED / MODIFIED / REMOVED Requirements
  specs/<capability>/spec.md  归档后的当前规格真源（由 archive 生成）
  changes/archive/            已归档变更
```

## 协作流程

1. 先确认是否已有相关变更：`openspec list`、`openspec spec list --long`；全文检索用 `rg`。
2. 新变更使用 kebab-case、动词开头的 `change-id`（如 `migrate-platform-to-bocomagent`）。
3. 规格文件写“系统必须做什么”，可测试场景用 `GIVEN / WHEN / THEN`；实现细节放 `design.md`，实施清单放 `tasks.md`。
4. 实施过程中只勾选 `tasks.md` 中已完成项；完成后先 `openspec validate <change-id> --strict`，再通过 `openspec archive <change-id>` 归入主规格。
5. 背景材料（`docs/`）只写事实与证据路径；决策与取舍写进 `design.md`。

## 本期基线（不可随意变更）

- SDK：固定基线 `bocom-euvd-bocomagent==1.3.5`、`agentscope==2.0.11`（`BocomAgentFramework` tag `v1.3.5` 的行内定制发行包，导入名仍为 `bocomagent`）；SDK whl 随仓库放在 `wheels/bocom_euvd_bocomagent-1.3.5-py3-none-any.whl`。`deploy/Dockerfile` 用于外网全量构建（SDK 从本地 `wheels/` 安装，其余依赖走默认公网源）；`deploy/Dockerfile.sdk-update` 仅更新 SDK 版本，兼容内网/外网/本地依赖（`DEP_SOURCE=internal|public|local`）。升级 SDK 需替换本地 whl、单独变更并回归 `adapters/bocomagent`。
- 实施顺序：环境 → 契约 → 能力 → 割接；按条目推进，进度以 `tasks.md` 勾选为准。
- 存储：与 SDK 一致使用 OceanBase（MySQL 模式，本地 `quay.io/oceanbase/oceanbase-ce:4.4.2-lts` / 2881），生产切换只改连接配置；Redis 6379 + `mock/start.sh --all`。SDK 运行态库 `bocomagent`（`OB_MYSQL_*`）、平台管理端库 `bocomadp`（`BOCOMADP_DB_*`，`platform_*` 表），同一实例各自维护。SDK 1.3.x 的 `DATETIME(6) DEFAULT (now())` 在 OceanBase 4.4 非法，由 `src/bocomadp/adapters/bocomagent/oceanbase_ddl.py` 在 `infra.boot` 前注册 DDL 兼容（不改 whl）。业务/SDK 外部服务配置以 `runtime/micro_config/microapp_config_{ENV}.py` 的 `app_env` 为真实源（1.3.5 已由 dotenv 迁到 py 字典，经 `register_app_env` 注入 `AppEnvSource`，不写 `os.environ`；当前有 sit/uat/local/prd，`uat` 与 `sit` 逻辑一致，`local` 外部服务指向 `deploy/mock` 本地 mock），按 `ENV` 直接匹配同名文件（不设默认 sit）；数据库、Redis、沙箱与模型接入配置由平台部署 env（`deploy/.env`）提供，SDK 直接复用同名环境变量，不在 `app_env` 中重复声明；不提供 `.env.*` 文件，本地手册旧段落不作为依据。
- 范围外：TTS、渠道 Channel、行内真实基础设施与微应用通道联调。

## 本仓库的迁移红线

- 目标 SDK 以 whl 形式消费；不改 whl 内路由、中间件、装配时序，不改框架运行态与 6 张管理态表结构。
- 企业能力通过 `agent_configs/`、`models/*.yaml`、`runtime/micro_config/microapp_config_*.py`（`app_env`）、`src/tools/*.py`、`src/plugins/`、`src/middlewares/` 等允许扩展点接入。
- 任何脱离 `app.main` 的自定义装配必须先调用 `patch_toolkit()`，并断言 `agent_factories > 0`。
- SDK 固定 1.3.5 本地 whl 基线；升级替换 `wheels/` 中的 SDK whl 后用 `deploy/Dockerfile.sdk-update` 替换（`DEP_SOURCE=internal` 走固定内网依赖源，`DEP_SOURCE=local` 仅用本地 wheels/，`WITH_DEPS=0` 不解析依赖）或全量重建，升级后回归 `src/bocomadp/adapters/bocomagent` 与 `tests/test_sdk_boundary.py`。
- 发布分支已完成 MCP 2.x 改造，禁止重复实施。

## 平台操作流程（产品约定）

### 环境划分
- 测试与生产各部署一个独立服务，环境差异只由部署参数（`deploy/.env*`、`ADP_*`）体现，不在代码内做 dev/prod 分支。
- 测试服务以开发调试为主：工作台内置助手为「智能体工厂」（`_agent-creator`），可创建/调试智能体；调试池容量配大，开发者创建的智能体大多未发布、走调试池。
- 生产服务以运行已发布智能体为主：工作台仍用同一个内置 `_agent-creator`，但后端按部署参数把它注册为「流程介绍助手」，只介绍平台流程并引导用户去测试环境「智能体开发」，不创建智能体；调试池只供审核员偶发调试。正式业务流量全部走已发布智能体的业务池。
- 工作台助手由部署参数 `ENV=prd` 在后端换配置实现，前端页面不变，代码内不拆第二套环境逻辑。

### 两类沙箱池（按会话模式与市场发布状态分流，非按环境分流）
- 会话创建时判定一次目标池归属并写入 `session_targets`，智能体与编排规则一致：调试会话（请求头 `X-Adp-Session-Mode: debug`，运行开发列表当前配置版本）→ 用户级固定调试池（配置 owner = `debug:{user}`），仅所有者与审核员/管理员可调用，即使目标已发布也不占业务池；正式会话仅在市场发布版本（审批通过即写入 `status=published` 市场行）经对话/接口调用时 → 业务池（配置 owner = `agent_code` 或 `orchestration:{intent_type}`），未发布目标返回 403。智能体列表的「版本」列始终只是配置版本，与真实发布对外无关。该 owner 是**配置归属键**（不含用户维度），供审核员按目标配置并发与运行时热层读取。
- 生产环境平台常驻引导助手关闭 workspace（`config.workspace=null`），直接在后端容器的智能体池运行，不创建沙箱/池容器，也不占调试池；测试环境的智能体工厂仍需要 workspace。
- 业务池物理沙箱按 `user::owner` 隔离（对齐原平台 `hash(user::agent)`）：同一用户同一 agent/编排的会话落到各自的 PVC 与池 Pod，不同用户同智能体物理隔离；同用户同目标的多会话按 `session_id` 哈希复用池内 Pod，一个容器可同时服务该用户的多个会话。智能体级 skills/.mcp 仍按裸 `agent_id` 跨用户共享。删除智能体/编排按裸 owner 标签清理该目标下所有用户的池资源。
- `max_active_pods` 是「单用户单目标池」的容器数上限（非全目标全局共享数），由审核员/管理员在并发配置中控制，审批通过后生效。未审核智能体不占业务池，统一走调试池。
- 业务池有总容器配额（默认 15，`ADP_BUSINESS_POOL_MAX_ACTIVE_PODS` / 运维管理 `business_pool_max_active_pods`），作为**审核期预算**：已配置业务目标的 `max_active_pods` 之和不得超过总上限，超额时拒绝保存并发配置/发布审批；运行时池按需创建、空闲回收，不因达到预算而硬拒绝用户会话；剩余容量作为空闲预留等待新场景审批分配，不预先启动空容器。
- 调试池大小与对话并发在运维管理配置（`debug_pool_max_active_pods` / `debug_pool_max_running`，环境变量为默认回退），不随开发者创建的智能体数量增长；同一用户调试会话共享池、目录级隔离，不同用户强隔离；测试环境可按需调大调试池，生产环境保持较小用于审核员偶发调试。
- 单容器会话上限（`per_user_sessions` / `ADP_PER_USER_SESSIONS`，默认 3，0 表示不限）：同一用户同一智能体在单个容器内的会话数上限，满上限后新会话跳过粘滞复用、分配到另一个容器（受该智能体 `containers` 容器配额约束）；消息入口不做用户级并发限流；前端暂不开放调整该参数。

### 职责角色（platform_roles 为真源）
- 身份只有管理员、审核员、普通用户三类，每个用户只选一个身份；普通用户无角色记录。
- `admin`：分配/回收角色（含增删审核员），隐含全部权限（含审核员权限）；默认账号 `admin` 始终为管理员、不可降级或删除，其余管理员可调整，最终只需保留 `admin`。
- `reviewer`：发布/删除审批，可查看他人智能体用于审核；同时具备运维（并发配置、限额、池容量）、精品上架与模板收录权限。
- 权限管理页：列表只展示已分配特殊角色（管理员/审核员）的用户并支持账号/登录名/姓名搜索；行内身份管理员/审核员二选一；“添加用户”由服务端按账号/登录名/姓名搜索已登记普通用户（限制返回条数，不拉取全量用户）并提升为管理员或审核员；清空角色恢复普通用户并从列表移除；普通用户首次登录自动登记，因此可被搜索添加。
- 测试环境普通用户与开发者能力一致（都可创建/调试自己的智能体）；生产环境不露出开发类菜单，开发统一回测试环境完成，差异由部署参数控制。
- 权限口径：模板收录与配置包导入仅审核员/管理员可用（模板“使用”对所有登录用户开放）；配置导出按智能体 owner 校验，普通用户可导出本人智能体，审核员/管理员可导出任意智能体。

### 身份认证与用户登记
- 平台请求身份优先取 SDK AuthMiddleware 从 `guwpToken` 解析并写入 `request.state.user` 的可信主体；不再信任 `X-User-ID`。SDK 对 `?User=` 仍按匿名处理；`require_authenticated` 在无令牌时允许 `?User=<userCode>` 直连登录（如 `?User=admin`，测试与生产均保留该管理入口，有效 guwpToken 始终优先）；两者都无则返回 401，前端提示刷新重新获取令牌。
- 首次用有效 `guwpToken` 登录（前端启动调用 `my-role`）自动登记 `platform_users`，并从 GUWP `queryUserInfo` 补全真实 `userName`（失败才回退 loginName）；普通用户即可在权限管理页被搜索并分配身份。
- 冷启动除默认 `admin` 外，另按部署参数 `BOCOMADP_BOOTSTRAP_ADMIN` 种入真实 GUWP userCode 作为引导管理员（本地默认 `zhenggong`），保证可用令牌登录后即有管理员权限。

### 智能体上线流程（测试开发 → 生产上架）
1. 测试服务：开发者创建并调试智能体，开发完成后导出配置。
2. 导出包内容 = SDK 原生配置（agent_config + skills/tools 绑定，经 SDK `/api/manage/agents/export`）+ 平台侧发布档案 + 并发配置；SDK 配置原样透传，平台信息由平台层附加。
3. 生产服务：审核员一键导入配置包 → SDK 配置落库、平台信息入待发布草稿态；**导入不等于上架**。
4. 审核员在审核页批准发布审批后，智能体才进入 `published`、进入市场/工作台，并落默认并发配置；导入后的并发/池配置在批准时生效。审批通过同时追加一个新版本并标记为正式对外版本，历史版本记录全部保留。
5. 版本双轨：智能体开发列表的「版本」列可切换开发态版本（只影响调试窗口，不碰正式版本指针）；运维管理「版本管理」控制市场/外部接口正式对外版本。未发布或开发态与正式版本不一致时，该智能体处于调试态，仅所有者与审核员/管理员可在调试窗口调用，外部接口直接调用返回 403。
5. 审核员可再从已发布智能体中挑选上架「平台精品」，供公开使用。

### 容量与扩容
- 业务池总容器配额固定并可配置，已审核场景按并发配置分配容器额度；生产剩余额度作为空闲预留，不自动分给调试池。
- 池容器按会话创建、空闲回收；**槽位模式开启时启动即默认按槽位数预热全部容器/Pod 并预热网关**（K8s 与本地 Docker 走同一接入层，按 `session-slot:{i}` 物理键建池，与会话命中键一致），避免首个用户承担冷启动。预热在后台任务执行，不阻塞 FastAPI lifespan 与前端就绪，关停时先取消预热再回收工作区。未开槽位模式时本地 Docker 池按需创建，显式预热需同时设置 `ADP_LOCAL_DOCKER_PREWARM_ENABLED` 与逗号分隔的 `ADP_LOCAL_DOCKER_PREWARM_USERS`（按 `user::owner` 键）；日常导入/上架不直接物理扩容。

### 平台预警告警与排障助手（契约真源以本文件与代码为准）
- 代码落点：`src/bocomadp/alerting/`（signals / metrics / rules / evaluator / store / notifier / lease / config / settings）、`src/bocomadp/routers/alerts.py`、`src/bocomadp/products/ops_tools.py`、`runtime/middlewares/alert_probe.py`；回归测试 `tests/test_bocomadp_alerting.py`、`tests/test_bocomadp_alerts_api.py`、`tests/test_bocomadp_alert_probe.py`、`tests/test_bocomadp_ops_tools.py`。不另建独立预警文档或体验页。
- 链路：`采集(signals) → 指标(metrics) → 规则(rules) → 评估(evaluator) → 状态(store) → 通知(notifier)`，全链路 fail-open，不得影响对话。信号写 Redis 分钟桶并按 ZSET 活跃 scope 索引批量 `MGET` 聚合；Redis 读失败必须标记 `data_available=false`（既不触发也不恢复，禁止误判恢复）；本地降级桶硬上限 4096；DB 不可用降级进程内，恢复后回灌。多副本通过 `lease.py` Redis 租约选主（仅持约副本评估与通知），Redis 不可用时放行。
- 接口 `/api/alerts/*` 共 10 个：`GET/POST /config`（统计窗口 `window_minutes` 1~1440）、`GET /history`（分页+多维筛选）、`GET/POST/PUT /rules`、`POST /rules/reset`、`POST /rules/test`（dry-run）、`PATCH/DELETE /rules/{rule_id}`。全部要求运维权限（`reviewer`/`admin`），认证取 `guwpToken`（管理直连 `?User=` 有效令牌优先），响应 `{code:0,message:"ok",data:...}`，错误 `401/403/404/409/422`。规则写入乐观锁：带 `expected_version`，冲突 409，不静默覆盖；每次写入版本 +1。
- 规则模型：字段仅 `rule_id`/`name`/`scope`/`agent_code`/`metric`/`op`/`threshold`/`severity`/`enabled`/`description`；身份 `rule_id`+`agent_code`，`scope=agent` 例外规则整条替换同 `rule_id` 全局规则，身份字段创建后不可改（PATCH 传入 422）；`threshold` 非负有限数值（拒绝 `NaN`/`Infinity`）；规则级 `for_occurrences`/`cooldown_minutes` 等防抖/冷却字段一律 422；损坏规则不覆盖审核员自定义规则。
- 指标字典（7 个，由 `GET /rules` 的 `available_metrics` 提供）：`concurrency_utilization`（gauge/ratio）、`concurrency_throttled`（counter/count）、`loop_utilization`（gauge/ratio）、`loop_exceeded`（counter/count）、`first_token_latency_ms`（gauge/ms）、`tool_call_failed`（counter/count）、`knowledge_search_failed`（counter/count）。内置默认 8 条规则首次启动播种，评估周期默认 30s，统计窗口默认 5 分钟。
- 告警事件：`fingerprint = rule_id:scope`，活跃与恢复同表（`platform_alert_events`），按 `status`（`active`/`resolved`，历史兼容 `acked`/`muted`）区分；`*_at` 为 UTC 无时区 ISO，前端按 UTC 解析。webhook 只发白名单字段，事件 `alert.fired`/`alert.resolved`/`alert.evaluator_unhealthy`；`alert.fired` 按部署参数 `ADP_ALERT_NOTIFY_COOLDOWN_SECONDS`（默认 300s，0 不抑制）全局冷却，首次命中立即通知，`alert.resolved` 不去重。
- 部署参数（`ADP_ALERT_*`）：`ENABLED=true`、`INTERVAL_SECONDS=30`、`WINDOW_MINUTES=5`、`NOTIFY_COOLDOWN_SECONDS=300`、`WEBHOOK_URL` 空（仅日志）、`WEBHOOK_TIMEOUT=5`、`HISTORY_LIMIT=500`、`CONCURRENCY_WARN_RATIO=0.8`、`LOOP_WARN_RATIO=0.8`、`FIRST_TOKEN_WARN_MS=3000`。探针件需 `app_env` 的 `MIDDLEWARE_MODULES` 含模块路径 `middlewares.alert_probe`（1.3.5 registry 协议：无 `middlewares.yml`、无 `:build`、参数内化在模块 `_DEFAULTS`）。三张平台表（`platform_alert_rules`/`platform_alert_events`/`platform_alert_settings`）由 `deploy/oceanbase/init/03-bocomadp-platform.sql` 预建，进程只校验不建表。
- 排障助手：内置 `_ops-assistant`，仅审核员/管理员可用，普通用户创建会话/发消息 403；6 个只读诊断工具 `platform_ops_*` 对非 operator 返回 `success=false`；工具输出必须脱敏凭证、Bearer 令牌与查询密钥，`?User=` 直连管理员入口按 `adp_direct_user` 识别操作者。
- 前端（`agent_platform`）对应「运维管理 → 告警管理 / 告警历史」：经 `src/services/monitorManageAPI.js` 调 `/api/alerts/*`，规则列表/表单按上述字段与身份不可改约束渲染，展示 `version` 与 `source`，写操作带 `expected_version`、409 后重新拉取；历史页支持 `agent_code`/`agent_name`/`metric`/`severity`/`status`/`rule_id` 筛选与 `limit`/`offset` 分页，统计窗口可运行期调整，导出为前端本地 CSV。
