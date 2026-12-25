# 技术设计：调试池分流与职责角色分离

## 1. 调试池分流

### 判定点与数据模型
- 会话创建中间件 `ChatConcurrencyGuard._handle_session_create` 是唯一收口：请求头 `X-Adp-Orchestration-Id` 或 body `agentCode` 解析目标后，在转发成功、写入 `session_targets` 时判定一次 `pool_class`。
- 会话模式由请求头 `X-Adp-Session-Mode: debug` 显式标识（开发列表「调试」/编辑页传入），运行开发列表当前配置版本；缺省为正式会话，仅市场发布版本可调用。智能体与编排规则一致，智能体列表的「版本」列只是配置版本，与正式对外发布无关。
- 判定规则（智能体与编排统一走 `is_target_published(target_type, code)`，审批通过即写市场 `status=published` 行，不另建版本模型）：
  - 会话模式为 `debug` → `pool_class=debug`，`pool_owner=debug:{user_id}`（按所有者/审核员校验身份，即使已发布也不占业务池）；
  - 正式会话且 `is_target_published(target_type, code)` 为真 → `pool_class=business`，`pool_owner=owner_key(target_type, code)`；
  - 正式会话未发布 → 403（仅所有者/审核员可在调试窗口调用）。
- 结果写入 `session_targets` 行的 `payload`（`pool_class` / `pool_owner`），不改表结构（payload 是 JSON 列）。新增 `session_targets.resolve_pool_owner(session_id)` 读取，带 30s 进程缓存；读取失败回退 `None`，由调用方按业务 owner 处理。

### workspace 归属：配置键与物理键分离
- `concurrency_target.py` 新增 `DEBUG_OWNER_PREFIX = "debug:"` 与 `debug_pool_owner(user_id)` 构造函数。
- `get_k8s_workspace` 计算 `owner_agent` 时：编排 ContextVar/绑定优先（保持不变）；否则若会话绑定存在 `pool_owner`，用它替代 `workspace_owner_key(...)` 的结果。`pool_owner` 是**配置归属键**（裸 `agent_code` / `orchestration:*` / `debug:{user}`），保持不含用户维度。
- `workspace_pool.physical_owner_key(user_id, owner)` 把配置键组合为**物理归属键** `user::owner`，仅用于 PVC / 池 Pod / 卷命名。`shared_pvc_workspace` 与 `local_docker_workspace` 的 `get_workspace` 用物理键派生 `agent_hash` / `pool_hash` / `shared_pvc_name`，而 `_get_pool_size(agent_id)` 与 Pod/PVC 清理标签仍用裸 owner。这样：
  - 审核员按智能体配置的并发（`agentscope:pool:{agent}`）不受用户维度影响；
  - 同智能体不同用户落到各自的 PVC / 池 Pod，实现用户级沙箱隔离（对齐原平台 `hash(user::agent)`）；
  - 同用户同智能体多会话按 `session_id` hash 复用池内 Pod；
  - 删除智能体/编排按裸 owner 标签一次清理该目标下所有用户的池资源。
- 智能体级共享资源（skills/.mcp，`agent_shared_pvc_name`）保持按裸 `agent_id` 派生，跨用户共享，不随会话池拆开——与原平台一致。
- `workspace_owner_key` 纯函数本身不改签名；调试池覆盖逻辑只在异步的 `get_k8s_workspace` 中完成，保持热路径无同步查库。

### 调试池容量
- `concurrency_config.py` 增加 `debug_pool_max_running()` 与 `debug_pool_max_active_pods()`，读 `PlatformSettings` 的新配置项（`ADP_DEBUG_POOL_MAX_RUNNING=2`、`ADP_DEBUG_POOL_MAX_ACTIVE_PODS=2`）。
- `ChatConcurrencyGuard.limit_for` 对 `pool_class=debug` 的目标上限不再走 `is_agent_approved` 的每次判定，而是在会话绑定的目标上限上叠加调试上限（取较小值）；保留现有未发布硬限 1 作为未绑定会话的兜底。
- 启动 `sync_runtime` 时把调试池的两个上限写入 Redis 热层 `agentscope:pool:debug:{user}` 由 manager 首次读取时按默认配置落位——采用「默认配置 + 热层可覆盖」模式，不为每个 user 写键。

### 为什么不引入 dev/prod 维度
生产与测试是两套部署服务，环境隔离在部署层完成；代码内再拆环境维度是重复建设。本变更解决的是单服务内两类负载的池隔离。工作台始终使用同一个内置 `_agent-creator`：后端按部署参数 `ENV=prd` 只替换该助手的参数（测试为智能体工厂，生产为流程介绍助手），前端页面不变，也不新增 agent_code。生产环境无普通用户创建路径，调试池仅服务审核员偶发调试；生产配置关闭 workspace（`config.workspace=null`），SDK `should_use_workspace()` 为 false，会话直接在后端容器的智能体池运行，不创建沙箱/池容器，也不占调试池。测试环境的智能体工厂仍启用 workspace 执行工具与文件处理。

## 2. 职责角色模型

### 单一真源
- `platform_roles` 的 `payload.roles` 是角色真源。身份只有管理员、审核员、普通用户三类：可分配角色仅 `admin` / `reviewer`，普通用户无角色记录。
- `admin` 隐含全部权限；非 admin 用户按 `payload.roles` 判定。
- `is_reviewer(user)` 保留为 `has_role(user, "reviewer")` 的兼容别名，避免大范围改动 owner 隔离与既有测试；但新增判定一律走 `has_role`。

### 兼容与迁移
- `platform_reviewers` 保留为 reviewer 的兼容视图：`is_reviewer` 同时接受 roles 真源与 reviewers 旧表命中；冷启动 `ensure_reviewers` 仍为旧表种 admin。新增/删除 reviewer 时同步写 roles 真源，保证两端一致。
- `require_reviewer` 作为审核门禁；`require_operator`（并发/限额）与 `require_curator`（精品上架、模板收录）均归并委托 `require_reviewer`，不新增身份类别；角色管理接口使用 `require_admin`。
- 权限口径：模板收录与配置包导入仅 reviewer/admin 可用（模板使用对所有登录用户开放）；配置导出按智能体 owner 校验，owner 可导出本人智能体，reviewer/admin 可导出任意。
- 权限管理页：列表仅展示已分配特殊角色（管理员/审核员）的用户，行内身份按管理员/审核员二选一；普通用户不随角色列表全量下发，“添加用户”经 `/api/agent/roles/candidates` 按账号/登录名/姓名服务端搜索并限制返回条数（默认 20）后选择提升；清空角色恢复普通用户并从列表移除；分配/清空均做末位管理员保护。
- 业务池容量：业务池物理沙箱按 `user::owner` 隔离到每用户每目标，同一用户同目标的多会话按 session_id 哈希复用池内 Pod；`max_active_pods` 语义为「单用户单目标池」的容器数上限，由审核员在并发配置中控制，审批通过后生效。`business_pool_max_active_pods`（默认 15）作为**审核期预算**：保存配置/审批前校验所有目标已分配容器数之和，超额拒绝；运行时池按需创建、空闲回收，不设硬闸拒绝用户会话（避免多用户并发先到先得）。调试池容器上限与对话并发（`debug_pool_max_active_pods` / `debug_pool_max_running`）在运维管理配置并经 Redis 热层生效；本地 Docker 池默认不启动预热。
- 用户登记：首次携带有效 GUWP token 登录（`GET /api/agent/market/my-role`）自动写入 `platform_users`；冷启动引导管理员由 `BOCOMADP_BOOTSTRAP_ADMIN` 指定真实 GUWP userCode。

### 接口
- `GET /api/agent/market/my-role` 返回全部角色（保留 `role` 首项兼容）；平台接口身份只取 SDK 网关用 guwpToken 解析的可信 GUWP userCode，无有效身份返回 401。
- `GET /api/agent/roles`、`PUT /api/agent/roles/{user_code}`、`DELETE /api/agent/roles/{user_code}`：admin 分配/回收角色；末位 admin 保护（至少保留一个 admin）。

### owner 可见性
- `visible_owner` / `require_record_access` / `require_agent_owner` 的"全量例外"限定为 reviewer（admin 隐含）；普通用户不因此获得越权访问他人智能体的能力。

## 3. 精品上架

- `products/market.py::list_market` 的市场行 payload 写入 `featured`（bool）；`_publish_profile` 与审批补插市场行时不带该字段（默认 false）。
- `GET /api/agent/market/featured`：改为查 `status=published` 且 `payload.featured == True`，不再截断前 10。
- `POST /api/agent/market/{agent_code}/feature`、`DELETE /api/agent/market/{agent_code}/feature`：require_reviewer；前置校验市场行 `status=published`。
- 前端市场页 `getAgentMarketList` 支持 featured 过滤参数，用后端字段区分「平台精品」与「全部已发布」，替换当前两个 tab 都取同一列表的行为。

## 4. 前端权限与入口

- `authAPI.js` 增补角色接口调用；`permission/index.jsx` 的角色树/用户池改为接后端数据，去掉静态 mock。
- `AppShell.jsx` 的 `canSeeMenu` 从 `ADMIN_ROLES=["reviewer"]` 扩展为按角色判断：审核/运维/精品入口要 reviewer 或 admin，权限管理要 admin；开发类菜单继续走 `nonAdminVisible` 的部署环境参数。
- 生产/测试差异继续由 `env.js` 的 `IS_PRODUCTION_ENV` 与菜单 `nonAdminVisible` 控制，不在角色里再拆 dev/prod。

## 5. 跨服务配置迁移（测试导出 → 生产导入）

- 新增平台门面模块 `products/transfer.py`，不改 SDK whl：
  - `export_config(agent_codes)`：调 SDK `manage_client.export_agents` 拿原生配置包（agent_config + skills/tools），再附加平台侧「发布档案（department/system_name/tag/publish_description）+ 并发配置（max_running/max_active_pods）」，打成平台增强包 `format=bocomadp-agent-package, version=1`。
  - `import_config(package, operator)`：先解包；SDK 部分原样调 `manage_client.import_agents` 落库并热更；平台部分把目标落为**待发布草稿态**（market status=reviewing + publish review pending），**导入不等于上架**。
- 权限：导出要求目标 owner（或 reviewer/admin）；导入要求 reviewer（admin 隐含），生产服务只有审核员能一键导入。
- 路由：`POST /api/agent/config/export`、`POST /api/agent/config/import`；导入前整包校验平台段，版本或并发字段非法直接 400 且 SDK 配置零写入。
- 生产部署（`ENV=prd`）关闭开发者提交发布 `POST /api/agent/market/{agent_code}/publish`：工作台用户创建的智能体保持未发布、只走调试池；上架只能由「导入 → 审批」完成。测试部署保留开发者提交发布入口。
- 上架：导入后由审核员在审核页走既有 `approve_review`（publish）流程，批准才置 published 并落默认并发配置；导入包里的并发配置在批准时应用到 `platform_concurrency_limits`。这样保留"导入需审批"的产品约定，审核门禁不被绕过。
- 包内并发配置只在批准时生效，且需满足单用户 ≤ 全局关系校验；校验不过则审批时提示，不阻断 SDK 配置落库。
- 扩容：并发/池上限超限时由运维在业务池配置内调整；超出容器池总容量才触发物理扩容，导入/上架本身不扩容。

## 6. 风险与回滚
- 分池判定写在新字段，旧会话解析不到 `pool_owner` 时回退业务 owner，行为与现状一致。
- 角色模型保留 reviewer 兼容视图与旧接口，owner 隔离不改变普通用户可见范围。
- 精品字段默认 false，`featured` 接口在无人上架时返回空列表，不影响现有市场展示（前端改用 featured 接口后需回归）。
- 导入包 SDK 部分原样透传，平台信息为附加段；解析失败整包拒绝，单条 SDK 失败按 SDK 既有逐条结果返回。
- 全部改动可通过还原本变更涉及的文件回滚，不触碰 SDK 基线与管理态表结构。
