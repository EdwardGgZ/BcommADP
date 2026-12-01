# 实施任务清单（一个月 / 4 周）

> 进度以本文件勾选状态为准。按 3 人并行估算：约 12 人周 / 60 人日。
> 角色分工：A＝SDK 与基础设施，B＝平台服务与上游契约，C＝配置/场景/前端与测试。
> 每周五为验收点；W2 与 W3 可并行，W4 统一割接。

## W1：基线与环境（第 1 周，约 12 人日）

- [ ] W1.1 `[sdk-integration]` A 锁定 SDK 基线为 `release-prd-261127` HEAD `29840ae`，确认 `agentscope==2.0.11`、`bocomagent` 1.1.4；从制品库取或本地重建 1.1.4 whl，写入单一锁文件。验收：`pip install` 可成功，导入名 `bocomagent`。
- [ ] W1.2 `[platform-service-adapter]` A 完成本地资源一键脚本：MySQL 8.4.6 容器（库 `bocomagent`、root/`bocomagent`、3306、utf8mb4）、Redis 6379 standalone、`mock/start.sh --all` 六服务。验收：脚本一条命令启动，`/healthz` 全部通过。
- [ ] W1.3 `[sdk-integration]` A 验证 `patch_toolkit()` 门禁；在自定义装配入口加统一 bootstrap 与 `agent_factories > 0` 自检。验收：绕过 `app.main` 的入口也能创建 Agent。
- [ ] W1.4 `[agent-config-migration]` C 建立最小 `agents.yml` + `models/*.yaml` + `.env.local`，跑通“建会话 → 发消息 → 读 SSE”。验收：最小闭环用例通过，日志出现 `Uvicorn running`（默认 8012）。
- [ ] W1.5 `[platform-service-adapter]` B 验证本地 GUWP Mock（9300）直连通道与 `/auth/me`；确认无凭证返回 401。验收：身份用例通过，微应用 SDK 缺失降级日志符合预期。
- [ ] W1.6 `[quality-gates-and-cutover]` C 将 W1 用例纳入 CI 冒烟。验收：CI 可重复执行并定位 capability。
- [ ] W1.7 `[quality-gates-and-cutover]` 全体 范围冻结评审：TTS、渠道、行内真实服务移出本期；确认 `SUPERVISOR`/`GRAPH` 处理口径。验收：OpenSpec `validate --strict` 通过。

## W2：服务契约与配置模式（第 2 周，约 16 人日）

- [ ] W2.1 `[platform-service-adapter]` B 上游调用方从 `/chat` + `/sessions/{id}/stream` 切到 `/api/sessions/{id}/messages` + `/stream`，处理 fire-and-forget 与订阅时序。验收：全链路问答与中断可用。
- [ ] W2.2 `[platform-service-adapter]` B AG-UI 事件、HITL confirm 与错误码映射；`bocom-chat-ui` 本地 5178 联调。验收：文本、工具、确认卡片、错误四类事件展示正确。
- [ ] W2.3 `[agent-config-migration]` A 验证 `CONFIG_SOURCE=database` + `CONFIG_SEED_FROM_FILES=true` 灌库，及 `file` 模式回退；核对 6 张管理态表只读、18 张表由框架建。验收：两种模式均可启动，配置热更/重启生效符合标注。
- [ ] W2.4 `[agent-config-migration]` A 处理 database 模式 `_convert_mng_configs` 不下发 `agent` 键的问题（补映射或临时切 file 模式）。验收：意图→Agent 映射生效。
- [ ] W2.5 `[platform-service-adapter]` A 接入 `middlewares.yml` + `trace_log` + `tool_permission`；验证 trace_id 贯通。验收：一次问答的日志可按 trace_id 串联。
- [ ] W2.6 `[sdk-integration]` C 验证自定义启动类 `StartupStep` 与插件类路径（`SESSION_TITLE_PROVIDER_FILE`、`ENTITY_RECALL_PROVIDER`）注入。验收：插件生效且失败可降级。

## W3：智能体与场景能力平移（第 3 周，约 16 人日）

- [ ] W3.1 `[agent-config-migration]` C 存量 Agent 定义转 `agents.yml`，冻结 system prompt、模型卡、权限模式；核对模型文件路径配置。验收：同输入下回复与工具序列等价。
- [ ] W3.2 `[agent-config-migration]` C 工具迁移：`@tool` + `CUSTOM_TOOLS_DIR`，MCP server 声明与中文名映射；验证分支 MCP 2.x `/mcp` 服务端可启动。验收：工具名、schema、权限行为一致。
- [ ] W3.3 `[agent-config-migration]` A 技能与记忆：`skills.yml` / `skills/` + `mock_skillhub`（9090）；记忆先用 `MEMORY_ENABLED=false`，按需用 `mock_memory`（9401）验证。验收：技能安装可用，记忆开关可切换。
- [ ] W3.4 `[agent-config-migration]` C 编排映射：链式→`PIPELINE_SEQUENTIAL`、广播→`PIPELINE_PARALLEL`、辩论→`DEBATE`；主从→`SUPERVISOR`（预装配或降级）；意图路由写 `intent_definitions.json`。验收：四类场景各一个可运行样例。
- [ ] W3.5 `[agent-config-migration]` C RAG/召回：`mock_faq`（9400）验证 FAQ 短路，恢复 `ENTITY_RECALL_PROVIDER` 插件类。验收：召回命中与延迟满足基线。
- [ ] W3.6 `[platform-service-adapter]` A 工作区隔离与权限：`WORKSPACE_ENABLED` + Agent 级开关 + 本地/opentrek 后端；OSS 留空走本地上传降级。验收：跨用户不可见，上传下载可用。
- [ ] W3.7 `[quality-gates-and-cutover]` B 补充分支新增测试（`test_tool_permission.py`、`test_trace_log.py`）到回归集。验收：回归集全绿。

## W4：验证、灰度与割接（第 4 周，约 12 人日）

- [ ] W4.1 `[quality-gates-and-cutover]` 全体 三层回归：框架层、服务层、企业适配层；性能基线不劣化。验收：用例通过率 100%。
- [ ] W4.2 `[quality-gates-and-cutover]` B 影子流量双跑：新旧服务同请求对比事件序列与最终回复，差异清单闭环。验收：无未闭环差异。
- [ ] W4.3 `[quality-gates-and-cutover]` A 灰度与回滚演练：按用户分批，配置热更/重启项分窗口；验证切回旧接口与 `CONFIG_SOURCE=file`。验收：演练在约定 RTO 内完成，无 P0/P1。
- [ ] W4.4 `[platform-service-adapter]` A 输出行内基础设施切换清单：`.env.{sit,uat,prd}` 中 OceanBase/Redis/GUWP/ELLM/OSS/记忆地址与凭据，代码零改动。验收：清单经平台方确认。
- [ ] W4.5 `[quality-gates-and-cutover]` C 文档交付：本地启动手册（以 `.env.local` 为准）、差异说明、已知缺口（TTS/渠道/微应用）。验收：第三方可按文档独立启动。
- [ ] W4.6 `[quality-gates-and-cutover]` 全体 OpenSpec 校验与归档。验收：`openspec validate --strict` 通过，`openspec archive` 完成，主规格更新。

## 依赖关系

```text
W1（基线/环境）──> W2（契约/配置）──┐
        └────────> W3（能力平移）──┴──> W4（验证/割接）
```

关键阻塞：

- W1.1：制品坐标与 1.1.4 whl 未确认前不进入编码。
- W1.2：本地数据库/Redis/Mock 未就绪，W1.4 之后全部阻塞。
- W2.4：`agent` 键映射未解决时，database 模式下的意图路由不可用。
- W3.4：`SUPERVISOR` 预装配或降级口径未定，主从场景无法验收。
