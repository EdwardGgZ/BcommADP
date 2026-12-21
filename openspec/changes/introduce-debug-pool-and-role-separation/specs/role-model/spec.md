# 规格增量：职责角色模型

## ADDED Requirements

### Requirement: 两类可分配的职责角色
系统 MUST 只支持 `admin`（管理员）与 `reviewer`（审核员）两类可分配角色，普通用户无角色记录；角色以 `platform_roles` 的 payload 为单一真源。每个用户的身份 MUST 为管理员/审核员/普通用户三选一，管理员隐含审核员权限。审核员具备发布/删除审批、运维（并发配置、限额、池容量）、精品上架与模板收录权限，管理员隐含全部权限。模板收录与配置包导入 MUST 仅对 reviewer/admin 开放（模板使用对所有登录用户开放）；配置导出 MUST 按智能体 owner 校验，owner 可导出本人智能体，reviewer/admin 可导出任意。

#### Scenario: 管理员分配审核员角色
- GIVEN 用户 alice 当前为普通用户（无角色）
- WHEN admin 通过角色接口为 alice 分配 reviewer
- THEN alice 可执行发布/删除审批、并发设置与限额操作及精品上架
- AND alice 仍不能调用角色管理接口（仅 admin 可调用）

#### Scenario: admin 隐含全部权限
- GIVEN 默认用户 zhenggong 具有 admin 角色
- WHEN 任意需要 reviewer 或 admin 的接口被 zhenggong 调用
- THEN 全部通过权限校验

### Requirement: 用户目录登记与权限管理
系统 MUST 在用户首次通过有效 `guwpToken` 登录时自动登记 `platform_users`；权限管理页列表 MUST 仅展示已分配特殊角色（管理员/审核员）的用户，行内身份按管理员/审核员二选一，不得全量下发普通用户；管理员 MUST 能通过服务端接口按账号/登录名/姓名搜索普通用户（限制返回条数）并添加为特殊角色；清空角色 MUST 恢复普通用户身份并从列表移除。分配或清空角色 MUST 保护末位管理员不被降级。

#### Scenario: 首次登录自动登记为普通用户
- GIVEN 用户首次携带有效 guwpToken 访问 `/api/agent/market/my-role`
- WHEN 该令牌解析出可信 userCode 且目录中尚无该用户
- THEN 系统写入 `platform_users`，该用户可在“添加用户”弹窗输入关键字后搜索到

#### Scenario: 管理员添加用户并分配审核员身份
- GIVEN admin 已登录权限管理页
- WHEN admin 从普通用户中搜索并选择 `u1`，分配身份为审核员
- THEN `u1` 出现在角色列表中且身份为审核员，行内身份为管理员/审核员二选一

#### Scenario: 清空角色与末位管理员保护
- GIVEN admin 将 `u1` 清空角色
- WHEN 清空成功
- THEN `u1` 恢复为普通用户并从角色列表移除
- AND 尝试清空最后一位管理员角色时返回 409

### Requirement: 管理员可分配与回收角色
系统 MUST 提供角色分配接口，且仅 admin 可调用；系统 MUST 保证至少保留一个 admin。

#### Scenario: 回收最后一个管理员被拒绝
- GIVEN 系统仅剩一个 admin 用户
- WHEN 该 admin 尝试移除自身 admin 角色
- THEN 请求返回 409，角色不变

#### Scenario: 回收审核员角色
- GIVEN alice 具有 reviewer 角色
- WHEN admin 回收 alice 的 reviewer 角色
- THEN alice 恢复为无角色普通用户

## MODIFIED Requirements

### Requirement: 运维接口按 reviewer 鉴权
系统 MUST 将并发设置与限额接口（`/api/concurrency-settings`、`/api/concurrency-limits`）的鉴权归并为 reviewer（admin 隐含通过）；普通用户返回 403。

#### Scenario: 普通用户不能改并发
- GIVEN 用户 bob 为普通用户（无角色）
- WHEN bob 调用 PUT /api/concurrency-settings
- THEN 请求返回 403

### Requirement: 审核接口按 reviewer 鉴权
系统 MUST 保持发布/删除审核接口的 reviewer 鉴权语义（admin 隐含通过）。

#### Scenario: 审核员批准发布
- GIVEN 用户 carol 具有 reviewer 角色，存在一条 pending 发布审批
- WHEN carol 批准该审批
- THEN 智能体进入 published，并落默认 max_running=1

### Requirement: owner 可见性例外限定
系统 MUST 仅对 reviewer 与 admin 开放"查看/修改他人智能体"的例外；普通用户不因此获得该例外。

#### Scenario: 普通用户不能越权改他人智能体
- GIVEN 用户 dave 为普通用户（无角色）
- WHEN dave 尝试修改他人创建的智能体配置
- THEN 请求返回 403
