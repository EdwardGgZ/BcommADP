# 规格增量：运行时池分流

## ADDED Requirements

### Requirement: 会话目标按会话模式与市场发布状态绑定池归属
系统 MUST 在创建会话时判定运行目标的池归属类别，并把结果持久化到会话绑定，供后续 workspace 解析使用。仅市场发布版本经正式对话或接口调用可占业务池；调试窗口运行智能体列表的配置版本，始终占调试池。

#### Scenario: 未发布智能体的调试会话绑定调试池
- GIVEN 智能体 `demo` 未通过发布审批
- WHEN 开发者创建以 `demo` 为目标的会话
- THEN 会话绑定记录 `pool_class=debug`、`pool_owner=debug:{创建者}`
- AND 该用户所有未发布智能体的调试会话共享同一 pool_owner

#### Scenario: 已发布智能体经正式对话或接口绑定业务池
- GIVEN 智能体 `prod_agent` 已在市场 published，且当前配置与正式版本一致
- WHEN 创建以 `prod_agent` 为目标的正式会话（无 `X-Adp-Session-Mode: debug` 请求头）
- THEN 会话绑定记录 `pool_class=business`、`pool_owner=prod_agent`

#### Scenario: 已发布智能体从开发列表点击调试绑定调试池
- GIVEN 智能体 `prod_agent` 已在市场 published
- WHEN 开发列表「调试」入口创建携带 `X-Adp-Session-Mode: debug` 请求头的会话
- THEN 仅智能体所有者与审核员/管理员可创建该会话
- AND 会话绑定记录 `pool_class=debug`、`pool_owner=debug:{创建者}`，不占业务池

#### Scenario: 生产环境引导助手不创建沙箱容器
- GIVEN 生产环境工作台内置助手 `_agent-creator` 配置为 `config.workspace=null`
- WHEN 普通用户创建以该助手为目标的会话
- THEN 会话不创建沙箱/池容器，智能体在后端容器运行
- AND 会话绑定不落入用户级调试池

#### Scenario: 已发布编排经正式对话或接口绑定编排业务池
- GIVEN 编排 `TASK.DECOMPOSE` 发布审批通过并已在市场 published
- WHEN 创建携带该编排目标的正式会话（无 `X-Adp-Session-Mode: debug` 请求头）
- THEN 会话绑定 `pool_class=business`、`pool_owner=orchestration:TASK.DECOMPOSE`

#### Scenario: 已发布编排从调试入口绑定调试池
- GIVEN 编排 `TASK.DECOMPOSE` 已在市场 published
- WHEN 编排编辑页调试窗口创建携带 `X-Adp-Session-Mode: debug` 请求头的会话
- THEN 仅编排所有者与审核员/管理员可创建该会话
- AND 会话绑定 `pool_class=debug`、`pool_owner=debug:{创建者}`，不占业务池

### Requirement: workspace 池归属解析读会话绑定
系统 MUST 在解析 workspace 池/PVC 归属键时，优先使用会话绑定中的 `pool_owner`；无绑定或绑定无 pool_owner 时回退现有 owner 推导逻辑。

#### Scenario: 调试会话落固定调试池
- GIVEN 会话绑定 `pool_owner=debug:alice`
- WHEN 该会话请求 workspace
- THEN workspace 配置归属键为 `debug:alice`
- AND 物理池键为 `alice::debug:alice`，池大小受调试池上限约束，不随智能体数量增长

#### Scenario: 旧会话无绑定回退兼容
- GIVEN 会话绑定不存在或缺少 pool_owner 字段
- WHEN 该会话请求 workspace
- THEN 归属键按原有 agent/family/编排规则推导

#### Scenario: 配置归属键与物理池键分离
- GIVEN 用户 `alice` 的业务会话目标为 `agent1`
- WHEN 该会话请求 workspace
- THEN 并发配置键仍为裸 `agent1`（审核员按智能体配置的并发不受用户维度影响）
- AND 会话 PVC / 池 Pod 的物理归属键为 `alice::agent1`（按用户+目标隔离）
- AND 智能体级共享资源（skills/.mcp）的 PVC 仍按裸 `agent1` 派生，跨用户共享

### Requirement: 业务池按用户与目标隔离物理沙箱
系统 MUST 用 `user::owner` 作为会话 workspace 的物理归属键，使同一智能体不同用户的会话落到各自的 PVC 与池 Pod，实现用户级沙箱隔离；同一用户同一目标的多会话按 `session_id` hash 复用池内 Pod。删除智能体/编排时 MUST 按裸 owner 标签清理该目标下所有用户的池资源。

#### Scenario: 不同用户同智能体物理隔离
- GIVEN 用户 `alice` 与 `bob` 各自创建以 `agent1` 为目标的业务会话
- WHEN 两个会话请求 workspace
- THEN 两者物理池键分别为 `alice::agent1` 与 `bob::agent1`
- AND 两者落到不同的 PVC 与池 Pod，会话数据不共享

#### Scenario: 同用户同智能体多会话复用池
- GIVEN 用户 `alice` 以 `agent1` 为目标创建两个不同会话
- WHEN 两个会话请求 workspace
- THEN 两者物理池键相同，按 `session_id` hash 路由到池内 Pod 复用
- AND 每个会话仍使用独立的 `/workspace/sessions/{session_id}` 工作目录

### Requirement: 调试池容量独立封顶
系统 MUST 用运维管理可配置的独立配置项限制调试池的对话并发与容器数，且该上限不随开发者创建的智能体数量增长。

#### Scenario: 大量调试智能体不放大池
- GIVEN 开发者创建了 50 个未发布智能体并逐个调试
- WHEN 系统分配调试会话并发与沙箱
- THEN 目标并发与池大小均受运维管理配置的 `debug_pool_max_running` / `debug_pool_max_active_pods` 约束

#### Scenario: 调试池与业务池互不影响
- GIVEN 业务池目标 `prod_agent` 配置了 max_running=5
- WHEN 调试池已满
- THEN 业务池目标的并发判定不因调试池占满而被拒绝（全局维度除外）

### Requirement: 业务池按场景目标分配容器额度并受总容量约束
系统 MUST 按场景智能体/编排目标分配业务池容器，`max_active_pods` 为「单用户单目标池」的容器数上限且由审核员/管理员配置；审核期所有业务目标已分配容器数之和 MUST 不超过业务池总容器上限（默认 15），超额时必须拒绝配置或审批。运行时池按需创建、空闲回收，不因达到总配额而硬拒绝用户会话；每个用户同目标的多会话按 `session_id` hash 复用池内 Pod。未审核智能体 MUST 不占业务池。

#### Scenario: 审核通过后按并发配置分配容器额度
- GIVEN 业务池总容器上限为 15，目标 `agent1` 审批通过的并发配置 `max_active_pods=5`
- WHEN 审批完成
- THEN `agent1` 的每用户池最多分配 5 个容器，业务池预算剩余额度为 10，不同用户各有独立的 `agent1` 池

#### Scenario: 运行时按需创建不硬拒绝
- GIVEN 业务池预算内已配置若干目标
- WHEN 某用户首次访问目标且其池不存在
- THEN 系统按需创建该用户的池容器，不因"总配额已分配完"而拒绝会话
- AND 空闲超时的池由 sweeper 回收

#### Scenario: 超额分配被拒绝
- GIVEN 业务池已分配容器数为 15
- WHEN 审核员再为其他目标申请 `max_active_pods=1` 或审批携带超额并发配置
- THEN 配置保存/审批被拒绝，超出上限的分配不生效

#### Scenario: 未审核智能体使用调试池
- GIVEN 智能体 `draft` 尚未通过发布审批
- WHEN 开发者调试 `draft`
- THEN 会话落入调试池，不占用业务池容器额度
