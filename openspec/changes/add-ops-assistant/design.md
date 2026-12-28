# 设计：平台内置运维排障助手（后端一期）

## 技术决策

### D1 独立内置码，不复用 `_agent-creator`
`_agent-creator` 承担智能体工厂/流程介绍职责，提示词与工具会创建、修改智能体，不适合排障场景。新增独立内置码 `_ops-assistant`，与 `_agent-creator` 并列纳入 `BUILTIN_AGENT_CODES`，复用同一套启动注册、工具注册与列表过滤机制。

### D2 提示词与工具职责分离
- `products/builtin_agents.py` 中定义排障助手提示词：先澄清目标、按工具查证、输出"结论/证据/建议/下一步"、只读、不编造、不返回凭证。
- `products/ops_tools.py` 提供只读诊断工具，由 `products/agent_tools.py` 通过 `runtime_tools.register(..., agent_codes=[OPS_ASSISTANT_CODE])` 绑定。
- 工具返回统一 JSON 字符串，失败返回 `{"success": false, "error": ...}`，与现有平台工具风格一致。

### D3 工具清单（只读）
1. `platform_ops_list_agents`：按关键词列出平台可见智能体，用于定位用户提到的 agent_code。
2. `platform_ops_get_agent_profile`：读取智能体基础配置、skills/tools/local_tools、workspace/knowledge/memory/context、系统提示词长度、发布态、并发配置；不返回系统提示词全文与凭证。
3. `platform_ops_get_session_errors`：读取指定会话或最近会话的消息摘要，提取错误结束原因、空白回复、工具失败与错误关键词摘录；消息读取透传当前登录用户身份，遵循 SDK 会话归属校验。
4. `platform_ops_get_agent_alerts`：读取近期告警（按小时过滤）与当前指标样本（首 token 延迟、并发水位/拒绝、loop 超限、工具/知识库失败）。
5. `platform_ops_get_runtime_status`：读取并发限额、调试池/业务池容器配置、槽位占用、Redis 信号可用性与目标生效并发配置。
6. `platform_ops_search_runbook`：检索内置排障手册（超时、回复失败、并发拒绝、工具失败、知识库失败、配置/发布问题、loop 超限）。

### D4 权限口径（一期仅审核员/管理员）
- 工具层：从 `get_session_context().user_id()` 取操作人；`is_reviewer`（admin 隐含）不通过则所有工具返回 `success=false`。
- 会话入口：`chat_concurrency_guard._allow_debug_access` 对内置智能体原本统一放行；改为 `_ops-assistant` 额外要求 `is_reviewer`，`_agent-creator` 保持所有已登录用户可用。
- 正式/调试模式：内置助手不进入市场发布体系，始终按未发布调试目标处理（`is_agent_published` 返回 false），由调试入口守卫承担权限判定。

### D5 数据边界与降级
- 工具输出统一做长度裁剪，系统提示词只返回长度，错误/工具输出截断。
- 会话消息仅能按 SDK 归属读取当前用户自己的会话；读取他人会话被 SDK 拒绝时返回可读错误与后续建议，不绕过 SDK。
- 告警/指标/槽位/并发任一数据源失败只返回局部错误字段，不使整个工具失败。
- 数据不可用时明确说明"未采集到相关数据"，不做推测性结论。

### D6 内置码回归
`AgentService.list_agents`、`market.is_agent_published`、`chat_concurrency_guard` 等均已通过 `is_builtin_agent` 识别内置码；新增内置码后补充列表排除、发布态、入口守卫测试，确认 `_agent-creator` 行为不回归。

## 风险与后续

- 一期不新增错误埋点，SDK 1.3.1 消息响应不含 `finished_reason/error` 字段时，会话错误摘要依赖内容启发式，存在漏报/误报；二期再补平台侧错误事件采集。
- 二期可增加容器/Pod 日志只读查询（仅 operator、限流脱敏）、前端入口与快捷问题、排障报告/工单导出。
- 后续如需向普通用户开放，只需按 `has_full_access` 扩展工具的 owner 过滤，不改变内置助手注册与入口机制。
