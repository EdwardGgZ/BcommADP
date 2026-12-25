# 变更提案：新增平台内置运维排障助手（后端一期）

## 为什么

平台用户在使用智能体（尤其已发布智能体）时经常遇到"智能体超时/一直转圈/回复失败/提示并发上限"等问题，目前只能人工翻配置、告警、会话记录和监控，缺少统一的排障入口。平台已有内置智能体注册、运行期本地工具、预警指标与历史告警、并发与槽位状态等基础能力，可以直接复用，不需要改 SDK whl。

## 做什么

1. **新增内置排障助手** `_ops-assistant`：平台启动期幂等注册，不进入开发列表/市场/发布体系，关闭 workspace（不占沙箱池）。
2. **只读诊断工具**：绑定到该内置助手，提供智能体列表与配置查询、近期告警与当前指标、并发/池/槽位运行态、会话错误摘要、本地排障手册检索。
3. **使用人群先限审核员/管理员**：
   - 会话入口守卫对 `_ops-assistant` 校验 `reviewer/admin`，普通用户创建会话/发消息返回 403；
   - 工具层同样校验操作人角色，非 operator 统一返回失败；
   - 所有工具只读，不修改配置、不执行写操作。
4. **内置码回归**：`OPS_ASSISTANT_CODE` 纳入 `BUILTIN_AGENT_CODES`，确保列表、市场、门禁等既有过滤逻辑对两个内置码一致生效，并补测试。
5. **前端入口**（后续阶段）：按推荐方案在 `AppShell` 顶部提供"问题排查"入口（Drawer）并在智能工作台/智能体市场露出入口卡片；本仓库后端一期先完成能力与契约。

## 影响面

- `src/bocomadp/ids.py`：内置码常量
- `src/bocomadp/products/builtin_agents.py`：多内置智能体注册与排障助手提示词
- `src/bocomadp/products/ops_tools.py`（新增）：只读诊断工具
- `src/bocomadp/products/agent_tools.py`、`products/tool_names.py`：工具注册与展示名
- `src/bocomadp/adapters/bocomagent/concurrency/chat_concurrency_guard.py`：排障助手访问守卫
- `src/bocomadp/sdk/manage_client.py`：会话消息读取支持透传调用方身份头
- 测试：内置智能体、排障工具、访问守卫、内置码回归

## 范围外

- 不改 SDK 固定基线 1.3.1 与 whl。
- 不做新的错误事件埋点/细粒度归因（第 1 项）。
- 不提供容器/Pod 日志查询（第 4 项）。
- 不新增加配置、删除、重启等写操作。
- 前端入口改造另行实施。
