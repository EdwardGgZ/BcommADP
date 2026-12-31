# 设计：平台内置运维排障助手（后端一期）

## 技术决策

### D1 独立内置码，不复用 `_agent-creator`
`_agent-creator` 承担智能体工厂/流程介绍职责，提示词与工具会创建、修改智能体，不适合排障场景。新增独立内置码 `_ops-assistant`，与 `_agent-creator` 并列纳入 `BUILTIN_AGENT_CODES`，复用同一套启动注册、工具注册与列表过滤机制。

### D2 提示词与工具职责分离
- `products/builtin_agents.py` 中定义排障助手提示词：先澄清目标、按工具查证、输出"结论/证据/建议/下一步"、只读、不编造、不返回凭证，并说明工具会按角色裁剪返回范围。
- `products/ops_tools.py` 提供只读诊断工具，由 `products/agent_tools.py` 通过 `runtime_tools.register(..., agent_codes=[OPS_ASSISTANT_CODE])` 绑定。
- 工具返回统一 JSON 字符串，失败返回 `{"success": false, "error": ...}`，与现有平台工具风格一致。

### D3 工具清单（只读，按角色裁剪）
1. `platform_ops_list_agents`：按关键词列出当前用户可见智能体（普通用户：本人创建或已发布市场；operator：全量），用于定位用户提到的 agent_code。
2. `platform_ops_get_agent_profile`：读取智能体配置、skills/tools/local_tools、workspace/knowledge/memory/context、系统提示词长度、发布态、并发配置；普通用户仅本人创建可看完整脱敏配置，他人已发布智能体只返回公开摘要（名称/描述/模型/发布态/并发），他人未发布拒绝；不返回系统提示词全文与凭证。
3. `platform_ops_get_session_errors`：读取指定会话或当前用户最近会话的消息摘要，提取错误结束原因、空白回复、工具失败与错误关键词摘录；消息读取透传当前登录用户身份，遵循 SDK 会话归属校验。
4. `platform_ops_get_agent_alerts`：读取近期告警（按小时过滤）与当前指标样本（首 token 延迟、并发水位/拒绝、loop 超限、工具/知识库失败）；普通用户仅返回本人/已发布智能体相关告警与指标，且不含全局指标；operator 可查看全局。
5. `platform_ops_get_runtime_status`：operator 读取全局并发限额、调试池/业务池容器配置、槽位占用、Redis 与目标并发配置；普通用户须指定 agent_code 且仅返回该可见智能体的并发配置、槽位占用与平台可用性摘要，不返回全局配额/槽位明细/Redis 细节。
6. `platform_ops_search_runbook`：检索内置排障手册，所有已登录用户可用。

### D4 权限口径（所有已登录用户可用，按角色裁剪数据）
- 会话入口：`chat_concurrency_guard._allow_debug_access` 对内置智能体（`_agent-creator`、`_ops-assistant`）统一放行所有已登录用户；内置助手始终按未发布调试目标处理（`is_agent_published` 返回 false），走调试池。
- 工具层：从 `get_session_context().user_id()`（缺失时回退 `?User=` 直连身份 `adp_direct_user`）取操作人；`is_reviewer`（admin 隐含）决定 `is_operator`，角色查询异常按普通用户最小权限处理。
- 普通用户可见范围：`created_by == operator` 或 `is_agent_published(code)`（市场正式发布且配置未漂移）；会话消息只能读本人会话。
- 工具描述与提示词同步说明角色裁剪，避免模型臆测未授权数据。

### D5 数据边界与降级
- 工具输出统一做长度裁剪与凭证脱敏，系统提示词只返回长度，错误/工具输出截断。
- 会话消息仅能按 SDK 归属读取当前用户自己的会话；读取他人会话被 SDK 拒绝时返回可读错误与后续建议，不绕过 SDK。
- 告警/指标/槽位/并发任一数据源失败只返回局部错误字段，不使整个工具失败。
- 数据不可用时明确说明"未采集到相关数据"，不做推测性结论。

### D6 内置码回归
`AgentService.list_agents`、`market.is_agent_published`、`chat_concurrency_guard` 等均已通过 `is_builtin_agent` 识别内置码；新增内置码后补充列表排除、发布态、入口守卫测试，确认 `_agent-creator` 行为不回归。

### D7 排障前置路由（方案 B）
- 新增 `products/ops_routing.py`：`classify_ops_query(text)` 纯确定性规则（强排障短语 + 主题词×故障词组合，并排除无明确排障意图的“创建/新建”需求），返回 `{matched, agent_code, category, matched_keywords, reason}`。
- 新增 `POST /api/assistant/route`（`platform_router`，所有登录用户可用）：输入 `{query}`，命中返回 `agent_code="_ops-assistant"`，否则为空；空 query / 超长（>2000）返回 422。
- 前端/调用方在**新建会话前**调用该接口；命中时显式以 `_ops-assistant` 创建会话，由入口守卫正常写入 `session_targets` 并按最终目标计算场景码、池与权限。平台不在已有业务会话里按消息内容改写 `agent`，避免与已绑定目标/池/场景码错位。

## 风险与后续

- 一期不新增错误埋点，SDK 1.3.1 消息响应不含 `finished_reason/error` 字段时，会话错误摘要依赖内容启发式，存在漏报/误报；二期再补平台侧错误事件采集。
- 普通用户排障会话仍走调试池（生产默认 2 个容器），大规模使用可能挤占调试池；后续按需为排障助手分配独立池归属键/配额。
- 二期可增加容器/Pod 日志只读查询（仅 operator、限流脱敏）、前端排障入口与快捷问题、排障报告/工单导出。
