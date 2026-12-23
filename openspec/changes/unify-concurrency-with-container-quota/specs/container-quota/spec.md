# 规格增量：容器配额并发控制

## ADDED Requirements

### Requirement: 全局并发上限以容器数表达并启动全预热
系统 MUST 用单一 `max_containers` 表达全局并发硬上限，该值同时是物理沙箱容器总数；启动时 MUST 一次性预热全部容器，使配额调整不触发容器增删。

#### Scenario: 生产预热全部容器
- GIVEN 生产部署 `max_containers=80`
- WHEN 平台启动
- THEN 创建 80 个稳定槽位容器（session-slot:0..79）并预热网关
- AND 运行中调整用途/场景配额不重建任何容器

#### Scenario: 全局容量约束唯一
- GIVEN 调试配额 `debug_containers=2`、各场景 `containers` 之和为 38、`max_containers=80`
- WHEN 管理员保存并发配置
- THEN 只要 `debug_containers + Σ场景containers ≤ 80` 即通过
- AND 不再存在独立的全局路数上限与业务池总容器变量

### Requirement: 场景并发上限为独占容器配额
系统 MUST 把每个业务场景（智能体/编排）的并发上限表达为独占容器数 `containers`，同一用户在该场景的多个对话粘滞复用同一容器，占用按用户计而非按对话数计。

#### Scenario: 同用户多对话复用一个容器
- GIVEN 场景 `客服A` containers=10，用户 alice 已占一个容器
- WHEN alice 对 `客服A` 再开两个对话
- THEN 两个新对话粘滞命中 alice 已占用的容器
- AND `客服A` 的容器占用计数仍为 1

#### Scenario: 场景占满后拒绝新用户
- GIVEN 场景 `客服A` containers=10 且已有 10 个用户各占一个容器
- WHEN 第 11 个用户发起对 `客服A` 的对话
- THEN 请求被拒绝并返回目标并发上限提示
- AND 不影响其他场景用户

### Requirement: 新增场景只能使用空闲配额
系统 MUST 在新增场景时校验 `debug_containers + Σ场景containers ≤ max_containers`，超出则拒绝；不得抢占其他场景已分配配额。

#### Scenario: 配额不足拒绝新增
- GIVEN `max_containers=80`、debug=2、已分配 53、空闲 25
- WHEN 新增场景申请 containers=30
- THEN 保存/审批被拒绝，提示剩余空闲配额
- AND 需先调小其他场景配额释放后才能通过

#### Scenario: 调小场景释放配额
- GIVEN 场景 `报表B` containers=20
- WHEN 管理员将其调小为 5
- THEN 释放 15 个配额，可供新场景审批分配
- AND 已占用容器不被强制驱逐，随会话归还自然回落

### Requirement: 调试池共享单一配额
系统 MUST 用单一 `debug_containers` 限制所有未发布智能体的调试会话容器数，不随开发者创建的智能体数量增长，且调试配额与业务配额之和不超过 `max_containers`。

#### Scenario: 调试会话共享配额
- GIVEN 生产 debug_containers=2
- WHEN 两个用户分别调试不同未发布智能体
- THEN 各占一个调试容器（粘滞复用）
- AND 第三个用户的调试会话被拒绝，业务场景不受影响

### Requirement: 单用户单容器会话上限
系统 MUST 保留 `per_user_sessions` 作为同一用户同一智能体在单个容器内的会话数上限（默认 3，0 表示不限）。槽位粘滞复用时 MUST 校验容器内已有会话数，达到上限后 MUST 跳过该容器并分配到另一个容器（受目标场景 `containers` 配额约束）；消息入口 MUST NOT 做用户级并发限流。

#### Scenario: 单容器会话满上限后分配到新容器
- GIVEN `per_user_sessions=3`、场景 `containers=2`
- WHEN 同一用户对同一智能体依次开启 6 个会话
- THEN 前 3 个会话落在第一个容器，第 4～6 个会话分配到第二个容器
- AND 消息请求不被用户级限流拒绝

#### Scenario: 场景容器配额不足时拒绝扩容
- GIVEN `per_user_sessions=3`、场景 `containers=1`
- WHEN 同一用户对同一智能体开启第 4 个会话
- THEN 因场景容器配额已用尽而拒绝，不新建第二个容器

#### Scenario: 上限为 0 表示不限
- GIVEN `per_user_sessions=0`
- WHEN 同一用户对同一智能体开启多个会话
- THEN 均粘滞复用到同一容器

### Requirement: 并发配置字段收敛
系统 MUST 把场景并发配置表达为单一 `containers` 字段；全局配置只暴露 `max_containers` / `debug_containers` / `per_user_sessions`，不再对外提供路数型与池总量型冗余变量。

#### Scenario: 场景配置单字段
- GIVEN 审核员保存某智能体并发配置
- WHEN 提交 `containers=10`
- THEN 真源与热层仅记录 `containers`
- AND `max_running` / `max_active_pods` 不再作为可写字段

#### Scenario: 旧数据单向兼容
- GIVEN 历史配置行含 `max_running` / `max_active_pods`
- WHEN 读取该行
- THEN 按迁移规则解读为 `containers`
- AND 不回写旧字段
