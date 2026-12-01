# Change: 平台集成框架迁移至 BocomAgentFramework SDK（一个月交付）

## Why

当前平台集成框架以 AgentScope 2.0 为核心，企业能力通过 `examples/agent_service/bocomadp/` 的注册/注入方式叠加。目标框架 BocomAgentFramework 是同一内核上的配置化服务平台（`bocomagent` whl + `bocom-starter` + `bocom-chat-ui`），概念层基本 1:1，但服务契约与配置真源差异显著。为在一个月内完成可验证的初期迁移，SDK 基线锁定 `release-prd-261127` 分支（HEAD `29840ae`），数据库与存储资源服务先在本地 Docker/Redis/Mock 环境接入，行内基础设施切换作为后续阶段。

## What Changes

- SDK 基线锁定 `release-prd-261127`：以分支代码为准，`agentscope==2.0.11`、`bocomagent` 1.1.4（Python ≥ 3.12）；解决 whl 制品坐标与仓库内缺失 1.1.4 成品的问题。
- 确定 SDK 消费边界：whl + 脚手架，业务侧只改允许的配置目录与扩展点（`StartupStep`、`plugins/`、`middlewares.yml`），不改 whl 内路由/中间件/装配时序及运行态表结构。
- 本地部署先行：MySQL 8.4.6 容器 + Redis 6379 + `mock/start.sh --all` 六类 Mock 服务；`CONFIG_SOURCE=database` + `CONFIG_SEED_FROM_FILES=true`，保留 `file` 模式回退。
- Agent/工具/技能/记忆/HITL/编排从 Python 装配迁移为配置真源；编排按后端 10 种 / 前端 7 种的实际能力映射，主从与状态图需预装配或降级。
- 平台服务契约迁移：会话与消息接口、AG-UI SSE、GUWP 身份（本地 Mock）、本地 MySQL/Redis、工作区隔离、trace_log 中间件。
- 缺口分级处理：MCP 2.x 该分支已完成，不再列入改造；TTS 与渠道 Channel 明确本期不做；RAG/召回用本地 FAQ Mock + 插件机制验证，行内服务后续接入。
- 四周内完成回归、双跑、灰度与回滚演练，并归档 OpenSpec 变更。

## Capabilities

### New Capabilities

- `sdk-integration`：发布分支基线、whl 制品、版本冻结、`patch_toolkit()` 门禁与分支扩展点。
- `agent-config-migration`：Agent/场景配置化、双配置模式、编排模式映射（含前后端能力差异）。
- `platform-service-adapter`：平台服务契约适配与本地数据库/Redis/Mock/对象存储降级接入。
- `quality-gates-and-cutover`：四周内的测试基线、双跑灰度、回滚与验收门禁。

### Modified Capabilities

- 无（本仓库为新建工作目录，首次建立规格基线）。

## Impact

- **代码**：本仓库新增配置工程与迁移脚本；原平台侧改造集中在装配入口、上游调用方、身份与存储适配，不改 AgentScope 官方源码。
- **配置**：`agent_configs/`、`models/*.yaml`、`.env.local`（及后续 `.env.{sit,uat,prd}`）为真源；启动自检校验 `agent_factories > 0`。
- **API**：`/chat` + `/sessions/{id}/stream` 切为 `/api/sessions/{id}/messages` + `/stream`；平台管理路由按框架 `/api/*` 重映射。
- **基础设施**：初期用本地 MySQL/Redis/Mock，生产通过环境变量切换 OceanBase/行内 Redis/GUWP/ELLM，代码不变。
- **兼容性**：上游调用方、前端协议需迁移；TTS、渠道 Channel、行内记忆与微应用通道不在本期范围。
- **风险**：制品坐标与 1.1.4 whl 获取是首要阻塞；`SUPERVISOR`/`GRAPH` 前端不可直接使用；database 模式 `agent` 键映射缺口需补。
