# BocomADP 工作约定

本目录是新工作目录，后续独立 git 仓库管理。用途：记录“基于 AgentScope 的平台集成框架迁移到 BocomAgentFramework SDK”的方案、规格与实施任务。SDK 基线固定为 `BocomAgentFramework` 的 tag `v1.3.1`（提交 `cdaba4b`，`bocomagent==1.3.1`、`agentscope==2.0.11`）；初期数据库与存储资源服务在本地部署接入，生产切换只改配置。SDK 升级时才需要回归适配层。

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

- SDK：固定基线 `bocomagent==1.3.1`、`agentscope==2.0.11`（`BocomAgentFramework` tag `v1.3.1`）；`wheels/` 内的 whl 随仓库提交并需与基线 tag 一致，或通过 `BOCOM_WHEEL_INDEX` 注入私有源。升级 SDK 需单独变更并回归 `adapters/bocomagent`。
- 实施顺序：环境 → 契约 → 能力 → 割接；按条目推进，进度以 `tasks.md` 勾选为准。
- 存储：本地 MySQL 8.4.6 + Redis 6379 + `mock/start.sh --all`；配置以 `bocom-starter/src/micro_config/.env.local` 为准，本地手册旧段落不作为依据。
- 范围外：TTS、渠道 Channel、行内真实基础设施与微应用通道联调。

## 本仓库的迁移红线

- 目标 SDK 以 whl 形式消费；不改 whl 内路由、中间件、装配时序，不改框架运行态与 6 张管理态表结构。
- 企业能力通过 `agent_configs/`、`models/*.yaml`、`.env.local`、`src/tools/*.py`、`src/plugins/`、`src/middlewares/` 等允许扩展点接入。
- 任何脱离 `app.main` 的自定义装配必须先调用 `patch_toolkit()`，并断言 `agent_factories > 0`。
- SDK 固定 1.3.1 基线；升级用 `Dockerfile.sdk-update` 替换 whl，升级后回归 `src/bocomadp/adapters/bocomagent` 与 `tests/test_sdk_boundary.py`。
- 发布分支已完成 MCP 2.x 改造，禁止重复实施。
