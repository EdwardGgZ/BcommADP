# Design: 一个月迁移至 BocomAgentFramework SDK（本地存储优先）

## Context

源框架是 AgentScope 2.0 上的企业集成层：核心 SDK + `create_app` 服务层 + `examples/agent_service/bocomadp/` 适配包。目标以 `/home/zhenggong/BocomAgentFramework` 的 `release-prd-261127` 分支（HEAD `29840ae`）为唯一 SDK 基线：`bocomagent` 1.1.4、Python ≥ 3.12、`agentscope==2.0.11`、`bocom-starter` 脚手架、`bocom-chat-ui` 前端。

分支现状关键点：

- `patch_toolkit()` 在 `app/main.py:19` 与 `config_runtime/bootstrap.py:109-111` 均被调用；自建 `/mcp` 服务端已完成 MCP 2.x 改造（`remote_agent_mcp.py:13-22`），不再阻塞。
- 配置支持 `file` / `database` 双模式；`.env.local` 使用 `CONFIG_SOURCE=database` + `CONFIG_SEED_FROM_FILES=true`（`:158-163`），本地手册中的 `CONFIG_SOURCE=file` 是旧口径。
- DAO 与配置表解耦，6 张表为管理态拥有：`scene_config`、`agent_config`、`agent_skill`、`agent_tool`、`skill_config`、`tool_config`（`dao/database.py:46-67`）；运行态配置 DAO 只读。
- 本地部署条件齐备：手册 `:17-24` 给出 MySQL 8.4.6 + Redis 6379；`mock/start.sh --all` 一键起 6 个 Mock（端口 9200/9300/9090/8080/9400/9401）；OSS 留空走本地降级。
- 编排后端 10 种可用，前端仅展示 7 种；`SUPERVISOR` / `GRAPH` 需业务预装配或退化（`ExecutionModePicker.tsx:19-27,94-107`）。
- 扩展点新增 `StartupStep` 自定义启动类、`plugins/` 类路径插件、`middlewares.yml`（`MIDDLEWARE_ENABLED` / `MIDDLEWARE_MODULES`）。

约束：一个月交付（4 周，按 3 人约 12 人周 / 60 人日）；初期只用本地数据库与存储资源；不改 whl 内实现；存量调用方与前端需同步切换。

## Goals / Non-Goals

**Goals**

1. 在一个月内交付可运行的 SDK 化迁移版本：单 Agent 全链路 + 四类编排 + 核心平台契约。
2. 本地 MySQL/Redis/Mock 环境完整跑通，形成可复制的启动与验收脚本。
3. 生产切换只改配置（`.env.{sit,uat,prd}`），不改业务代码。
4. 建立回归、双跑、灰度、回滚的最小闭环并完成演练。

**Non-Goals**

1. 不改 AgentScope 官方源码，不 fork 目标 whl。
2. 本期不接行内 OceanBase/GUWP/ELLM/对象存储/记忆服务（仅留配置与切换清单）。
3. 本期不做 TTS、渠道 Channel、真实微应用通道联调。
4. 不做高于 2.0.11 的 AgentScope 升级，不重写业务逻辑本身。

## Decisions

### D1：SDK 消费边界与分支扩展点

- **Decision**：业务侧只改 `agent_configs/`、`models/*.yaml`、`.env.local`、`src/tools/*.py`、`src/plugins/`、`src/middlewares/`；框架能力走 whl，自定义启动用 `StartupStep`。
- **Rationale**：分支提供 `StartupStep`（`common/startup/base.py:56-129`）、插件类路径、`middlewares.yml`，足以覆盖平台差异，不必改 whl。
- **Alternatives**：继续维护 `bocomadp` 适配包——双轨装配，否决。

### D2：版本与制品坐标

- **Decision**：以分支 `requirements.txt:2` 的 `agentscope==2.0.11` 与 `setup.py:95-96` 的 `bocomagent` 1.1.4 为准；`bocom-starter/requirements.txt:1`（`bocom-euvd-bocomagent>=1.1.3`）与 `pyproject.toml:7`（拼写缺 `t`）仍需在制品库确认；仓库 `wheels/` 无 1.1.4 成品，需重建或从制品库取。
- **Rationale**：文档 `Agent.md` 仍写 2.0.5，升级文档为历史口径；分支代码是当前真源。
- **Alternatives**：按文档 2.0.5——与 MCP 2.x 及分支 API 不一致，否决。

### D3：`patch_toolkit()` 启动门禁

- **Decision**：自定义入口统一经 bootstrap 封装：先 `patch_toolkit()`，再断言 `agent_factories > 0`；标准入口复用同一自检。
- **Rationale**：`toolkit_compat.py:1135-1169`；`config_runtime/bootstrap.py:109-111` 已有调用，自定义路径仍需覆盖。
- **Alternatives**：只在 `app.main` 保证——本地调试入口静默失败，否决。

### D4：配置驱动与双模式

- **Decision**：初期使用 `CONFIG_SOURCE=database` + `CONFIG_SEED_FROM_FILES=true`：管理态表由框架建并从 `agent_configs/` 灌库；同时保留 `file` 模式作为回滚/快速验证路径。意图编排字段写在 `intent_definitions.json`，Agent 映射写在 `intent_skill_mapping.json`。
- **Rationale**：`.env.local:158-163`、`manage/__init__.py:20-70`；两种 Provider 互相设闸门防误用。
- **Alternatives**：只用 file 模式——无法验证 database 模式的生产路径；只用 database 模式——本地排障困难，否决。

### D5：服务契约与身份

- **Decision**：上游切到 `/api/sessions` + `/api/sessions/{id}/messages` + `/stream`；AG-UI SSE 由框架产生；身份统一 GUWP。本地用 `mock_guwp_server.py`（9300）验证直连通道；微应用 SDK 缺失时降级 HTTP 直连视为预期。
- **Rationale**：本地手册 `:124-142` 明确微应用通道需行内真实 SDK；`X-User-ID` 在源框架只是临时方案。
- **Alternatives**：保留旧路由兼容层——需复制 whl 路由，否决。

### D6：本地数据库与存储资源优先

- **Decision**：初期运行形态为本地 Docker MySQL 8.4.6（库 `bocomagent`、root/`bocomagent`、3306、utf8mb4）+ Redis standalone（127.0.0.1:6379、DB 0）+ 6 个 Mock 服务；表由 `init_db` 自动创建，管理态 6 表只由框架写；OSS 配置留空走上传本地降级；FAQ 与记忆默认关闭，按需用 mock 开启。
- **Rationale**：`.env.local:39-62,127-156` 已给出全套本地值；手册 `:38-52` 提供容器启动参数（不得加 `mysql_native_password`，MySQL 8.4 已移除）；`get_oss_client()` 无配置时返回 None，`upload.py` 有本地分支。
- **Alternatives**：直接接行内 OceanBase/Redis/GUWP——依赖行内网络与审批，一个月内不可控，否决；用 SQLite 替代——与 aiomysql/OceanBase 方言不一致，否决。
- **生产切换**：只替换 `.env.{sit,uat,prd}` 中数据库/Redis/GUWP/ELLM 地址与凭据，代码与配置结构不变。

### D7：多智能体编排映射

- **Decision**：链式→`PIPELINE_SEQUENTIAL`、主从→`SUPERVISOR`、广播→`PIPELINE_PARALLEL`、辩论→`DEBATE`；`SUPERVISOR` 因前端隐藏，采用 `demo_orchestration` 式业务预装配或降级为 `PIPELINE_PARALLEL`，并通过意图路由触发。
- **Rationale**：后端 10 种（`pattern_type.py:11-58`）可用，前端白名单仅 7 种（`ExecutionModePicker.tsx:19-27,38-45`）；未装配的 `SUPERVISOR` 退化为普通主控，`GRAPH` 报 `CompiledGraph 未设置`。
- **Alternatives**：把主从直接暴露在前端面板——分支前端不支持，否决。

### D8：缺口能力分级

- **Decision**：MCP 2.x 分支已完成，仅做启动验证；RAG/召回用 `mock_faq_server.py`（9400）+ `ENTITY_RECALL_PROVIDER` 插件验证，行内 `EmbeddingService` 后续接入；TTS、渠道 Channel、微应用通道本期不做。
- **Rationale**：`remote_agent_mcp.py:13-22`；`recall_provider.py:1-8,100-126` 提供插件注入；发布通知 TTS 仍为后续计划。
- **Alternatives**：本期自研 TTS/渠道——超出一个月范围，否决。

## 四周实施路径

| 周 | 主题 | 关键交付 |
| --- | --- | --- |
| W1 | 基线与环境 | 分支/制品锁定；本地 MySQL+Redis+Mock 一键脚本；最小 Agent 会话/SSE 闭环 |
| W2 | 契约与配置 | 上游 API 切换；AG-UI/HITL/前端；双配置模式灌库；GUWP Mock；trace_log |
| W3 | 能力平移 | Agent/工具/技能/MCP/记忆配置化；四类编排；FAQ/召回插件；工作区权限 |
| W4 | 验证与割接 | 三层回归；影子双跑；灰度与回滚演练；差异说明与 OpenSpec 归档 |

每周五为验收点；W2 与 W3 由不同模块组并行，W4 统一割接。

## 风险与缓解

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| 制品坐标未确认 / `wheels/` 无 1.1.4 | 依赖安装失败 | W1 首日门禁；本地重建 whl 并从制品库核对坐标 |
| 本地 MySQL 8.4 认证参数误用 | 容器启动失败 | 严格按 `.env.local` + 手册 `:38-52`，不加 `mysql_native_password` |
| 手册与 `.env.local` 口径冲突 | 连错库/端口 | 以 `.env.local` 和分支代码为准，手册旧段加标注 |
| 管理态 6 表被手改 | 升级后结构冲突 | `init_db` 建表 + 只读 DAO，禁止业务侧 DDL |
| database 模式 `agent` 键不下发 | 意图映射缺失 | 补 `_convert_mng_configs` 映射或临时用 file 模式 |
| `SUPERVISOR`/`GRAPH` 前端不可用 | 编排配置失败 | 预装配实例或降级 `PIPELINE_PARALLEL`，明确验收口径 |
| 四周范围过宽 | 交付质量下降 | W0 冻结范围；TTS/渠道/行内真实服务移出本期 |
| 微应用 SDK 本地缺失 | 身份链路只能验证直连 | 预期降级；行内联调列入后续 |

## 回滚

1. 保留旧 AgentScope 服务与数据快照，四周内不销毁。
2. 上游通过网关/配置开关切回旧 `/chat` + `/sessions/{id}/stream`；SDK 侧切回 `CONFIG_SOURCE=file`。
3. 新服务本地数据按时间窗口丢弃或同步回旧库，避免污染。
4. 回滚后执行最小闭环用例（装配、会话、SSE、身份）验证。

## Open Questions

1. `bocomagent` 1.1.4 whl 的正式制品坐标与获取方式（私有源名 vs 本地 `wheels/` 重建）。
2. 本地 MySQL 库名以 `.env.local` 的 `bocomagent` 为准，还是统一到 `migrations/ddl.sql` 的 `bcomagtdb`？
3. `SUPERVISOR` 主从场景本期采用预装配还是降级为 `PIPELINE_PARALLEL`？
4. database 模式 `agent` 键映射缺口由框架侧补，还是本期临时用 file 模式？
5. 四周后的行内基础设施（OceanBase/GUWP/ELLM/对象存储）切换由谁负责、何时排期？
