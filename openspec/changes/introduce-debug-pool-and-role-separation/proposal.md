# 变更提案：调试池分流与职责角色分离

## 为什么

当前平台把两类不同性质的负载混在同一套沙箱池模型里，并把多种职责混在一个 `reviewer` 角色里：

1. **沙箱争抢**：池按 `owner`（智能体 code / 编排键）独立建组，任何开发者在测试服务里每新建一个智能体并调试，都会为其建立一个默认 1 路的池；已发布的场景智能体另有 `max_active_pods` 配置。集群容器总量有上限时，开发调试与场景运行互相抢占。生产/测试是两套独立部署，不需要在代码内再做环境分支。
2. **权限混同**：审核、运维（并发/限额）、精品挑选共用 `platform_reviewers` 一份名单，无法按职责分配；`roles` 域有表无写入接口；前端权限管理页是 mock。审核员"把场景智能体挑进精品公开"没有对应字段与接口，`featured` 只是 published 的前 10 条截断。

## 做什么

1. **按发布状态分流沙箱池**：会话创建时判定一次目标是否已发布，写入 `session_targets` 的绑定；workspace 归属解析读该绑定。已发布目标与编排走业务池（现有 owner 键），未发布智能体的开发调试走固定调试池（owner 为 `debug:{user}`，池大小由全局配置封顶）。不改 SDK whl、不改运行态与 6 张管理态表。
2. **职责角色模型**：身份收敛为管理员、审核员、普通用户三类；`platform_roles` 单一真源只保留 `admin` 与 `reviewer` 两类可分配角色，普通用户无角色。审核员兼有发布/删除审批、运维（并发/限额/池容量）与精品上架权限，管理员隐含全部权限并独占角色管理。保留 `platform_reviewers` 作为 reviewer 的兼容视图。
3. **精品上架**：市场行 payload 增加 `featured` 字段；新增 reviewer 权限的上架/下架接口，前置条件为已 published；`featured` 查询改为按该字段过滤；前端市场页据此区分「平台精品」与「全部已发布」。
4. **前端权限管理**：权限管理页接后端角色接口替换 mock，管理员可分配/回收审核员；菜单可见性按新角色扩展，生产/测试入口差异继续由部署参数控制。
5. **权限口径**：模板收录与配置包导入仅审核员/管理员可用（模板使用对所有登录用户开放）；配置导出按智能体 owner 校验，普通用户可导出本人智能体，审核员/管理员可导出任意智能体。

## 影响面

- 适配层：`concurrency_target.py`、`session_targets.py`、`chat_concurrency_guard.py`、`workspace_k8s.py`、`concurrency_config.py`
- 领域层：`products/identity.py`、`products/ownership.py`、`products/usage.py`、`products/market.py`
- 前端：`agent_platform` 的 `menu.js`、`AppShell.jsx`、`authAPI.js`、`permission/index.jsx`、`frequentApps/index.jsx`
- 测试：分池判定、角色门禁、精品上架、前端构建与浏览器 UI 冒烟

## 范围外

- 不改 SDK 固定基线 1.3.1 及 whl 内实现。
- 不改 `deploy/.env.prd`；生产/测试各部署一个服务，环境差异仅由部署参数体现。
- 不引入跨服务共享的全局配额账本。
