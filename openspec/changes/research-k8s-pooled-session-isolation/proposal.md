# Change: 研究并原型验证 K8s 常驻 Pod 池的会话级隔离方案

## Why

当前 BocomADP 已移植原平台 `SharedPvcK8sWorkspaceManager`（per `(user, agent)` 一块 RWX PVC + 池化 Pod + `sessions/{sid}` 目录软隔离）。该方案满足"跨用户隔离 + 不频繁启停 Pod"，但同一用户同一智能体的多个会话之间只是目录软隔离，无 OS 级边界，且跨实例槽位账本、并发准入等机制仍存在断链。

`/home/zhenggong/Design_Agent_Platform` 提供了一套已落地的不同路线：预暖容器池常驻复用、一会话独占一容器、容器内私有可写层作工作区、MinIO 作为会话持久化权威源、FIFO 准入队列与 per-user 配额。它同时满足"容器不频繁启停"与"会话级物理隔离"，且隔离强度高于目录软隔离；但它的编排层直接耦合 Docker API / `docker.sock` / 容器名直连，与 K8s 运行形态不同。

在投入架构级重构之前，需要先以低成本厘清：这套机制在 K8s 上的可行形态、工作量与风险，以及是否值得替换/补充现有 SharedPvc 方案。本期只做研究与原型，不改生产方案、不改 SDK whl、不推翻已完成移植。

## What Changes

- 形成一份 K8s 落地设计：把"常驻 Pod 池 + 每 Pod 单会话 + 私有 EmptyDir 工作区 + 对象存储归档/恢复 + 集中准入队列 + per-user 配额"映射到 K8s 原生语义（StatefulSet/Pod、EmptyDir、Service DNS、Redis 账本、NetworkPolicy）。
- 明确必须重写与可直接借鉴的边界：后端自管容器编排层要重写为 K8s Pod 管理；准入/排队协议与会话恢复设计可保留。
- 规避参考项目已暴露的缺陷：进程内单例池多副本各自为政、槽位账本不共享、`docker.sock` 直通、控制面无鉴权端口外泄、鉴权与隔离口径不一致。
- 产出一个可在本地 Docker Desktop K8s 上运行的**最小原型**：验证常驻 Pod 池、会话占用/归还、目录/卷隔离、跨会话恢复、并发准入四项核心行为（不含前端、不含生产流量）。
- 给出结论与建议：保留 SharedPvc / 替换为池化隔离 / 两者并存按配置切换，附工作量与风险估算（不使用任务周期措辞）。
- 补全目标态设计：会话粘滞窗口（同用户短时间集中一个容器）+ 无状态沙箱归还复用（闲置/关闭后恢复初始状态给其他用户）+ 会话数据与产物外置对象存储（切换时按会话取回）。明确当前生产用 MinIO / 后续迁移行内 OSS 的 `SessionArchiveStore` 抽象、SDK 1.3.1 不改 whl 的 stage-in/out 挂接点、以及不串数据的强制清空/DEGRADED 闸门。

## Capabilities

### New Capabilities

- `k8s-pooled-workspace`:K8s 上常驻 Pod 池 + 单会话独占 + 私有工作区 + 对象存储恢复 + 集中准入的会话隔离能力规格（本期仅规格与原型，archive 后再成为真源）。

### Modified Capabilities

- 无。本期不改现有 `workspace-and-files` 等已归档规格。

## Impact

- 新增 `openspec/changes/research-k8s-pooled-session-isolation/` 下的 proposal/design/tasks/spec 增量与原型代码目录。
- 不改 `src/bocomadp/adapters/bocomagent/` 现有 SharedPvc 移植代码，不改 SDK 1.3.1 whl，不改运行时配置默认值。
- 原型仅在本地 K8s 集群运行，不接触生产命名空间与生产对象存储。
