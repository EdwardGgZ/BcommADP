# Tasks: 研究并原型验证 K8s 常驻 Pod 池的会话级隔离方案

## 1. 调研与证据固化

- [x] 1.1 穷尽调研 `Design_Agent_Platform` 的容器池、会话隔离、并发准入、持久化机制，记录精确证据路径
- [x] 1.2 调研 SDK 1.3.1 与 BocomADP 现有 SharedPvc 方案，确认本变更不改生产代码与 SDK whl
- [x] 1.3 梳理参考项目自暴露缺陷（进程内单例池、控制面无鉴权端口外泄、docker.sock 直通、配置固化），作为 K8s 设计规避项
- [x] 1.4 产出 proposal.md / design.md / specs 增量 / tasks.md

## 2. K8s 设计映射（文档内完成）

- [x] 2.1 完成参考机制到 K8s 原生语义的组件映射（StatefulSet/EmptyDir/Headless Service/Redis 账本/NetworkPolicy）
- [x] 2.2 定义会话生命周期（准入→占用激活→执行→归还→异常重建→驱逐）
- [x] 2.3 定义多副本共享账本与安全边界（鉴权、路径白名单、RBAC）
- [x] 2.4 明确与现有 SharedPvc 的关系：不改生产代码、独立命名空间原型
- [x] 2.5 补全目标态设计：会话粘滞窗口 + 无状态沙箱归还复用 + 对象存储外置（design.md 第 7 节）
- [x] 2.6 明确 MinIO/行内 OSS 的 `SessionArchiveStore` 抽象、SDK 1.3.1 不改 whl 的 stage-in/out 挂接点、不串数据的 DEGRADED 闸门
- [x] 2.7 新增粘滞复用、按会话恢复、技能不随归档、后端可替换四类规格场景

## 3. 核心机制原型（已实施，后端无关）

- [x] 3.0a `session_archive.py`：SessionArchiveStore 端口 + LocalDirArchiveStore（零依赖）+ S3ArchiveStore（MinIO/OSS，boto3 可选），会话键白名单防穿越
- [x] 3.0b `slot_pool.py`：固定槽位粘滞复用、stage-in/out、跨用户归还清空、单会话独占、DEGRADED 闸门与 rebuild、超时 sweep
- [x] 3.0c 单测覆盖粘滞命中、跨用户隔离、容量拒绝、归档恢复、关闭即归还、不串数据、归还失败降级、超时回收（12 passed）

## 3D. 通用接入层与本地 Docker 闭环（已实施，后端无关）

- [x] 3D.1 `local_docker_workspace.py` / `shared_pvc_workspace.py` 的 `get_workspace` 增加成对可选参数 `physical_owner` / `workspace_root`，槽位键覆盖用户级物理键；本地 Docker 以槽位宿主目录绑定挂载，单槽位单容器
- [x] 3D.2 `session_slot_workspace.py` 通用接入层：`SessionSlotConfig`（`ADP_SESSION_SLOT_` 前缀，默认关闭）、`SessionSlotWorkspace`（stage-in 去重、get/release/sweep/close）、进程内单例与生命周期钩子
- [x] 3D.3 挂接 `get_k8s_workspace`（stage-in）、会话删除钩子（stage-out）、`WorkspacePrewarmStartup.shutdown`（关闭）；关闭时全部 no-op，走原有用户级隔离
- [x] 3D.4 `slot_pool.py`：归还只清空 `sessions/` 子树保留 `shared/`（skills/.mcp 不随归档）、新增 `session_slot()` 与 `acquire(stage_in=)` 去重、`slot_root()` 暴露稳定挂载源
- [x] 3D.5 测试：接入层闭环 7 项 + 本地 Docker 槽位挂载 2 项；真实 Docker daemon 独立 scope 跑通 9 项闭环（绑定挂载可见/粘滞/跨用户隔离/关闭清子树/全关归还/同槽位复用干净）；全量 326 passed、compileall、OpenSpec strict 校验通过
- [x] 3D.6 归还清空改为经沙箱 backend 执行（`on_clear_session` 钩子）：容器内 root 写入文件宿主无权删的缺口已修复；workspace 关闭时经 manager 重新激活同一槽位再删，失败转 DEGRADED
- [x] 3D.7 MinIO 作为当前生产对象存储正式接入：boto3 生产依赖、compose minio 服务与 healthcheck、`.env.example`/`.env.prd` 配置；真实 MinIO 跑通 S3 端口 5 项 + 真实 Docker+MinIO 全链路 5 项（root 文件归档/后端清空/stage-in/同槽位跨用户复用不串数据）
- [x] 3D.8 生产临时 Docker 定位：`config.py` 对生产 `local_docker` 由硬拒绝改为允许但强告警（docker.sock 宿主 root 风险保留提示）；AGENTS.md 安全红线不变
- [x] 3D.9 stage-in/out 文件搬运全部端口化并经沙箱 backend 执行：`SlotPool` 增加 `on_stage_out` 钩子，接入层经 workspace backend 的 `list_dir(recursive=True)`/`read_file`/`write_file` 双向搬运，workspace 关闭时经 manager 重新激活同一槽位；K8s（宿主不可见）与本地 Docker 统一走 backend 路径。测试：宿主目录始终为空的 fake 沙箱双向验证 2 项 + 真实 Docker+MinIO 全链路 6 项；全量 328 passed
- [ ] 3D.10 真实 K8s 集群端到端验证（内网集群可用后）：确认 backend 搬运在 Pod PVC/EmptyDir 上的吞吐与延迟；本期已完成代码路径与 fake/本地 Docker 验证，不在无集群环境宣称已验证

## 3K. 本地 K8s 原型（待实施，需可用集群）

- [ ] 3.1 创建独立命名空间与最小控制面 Pod（activate/deactivate/exec 内部端点），只在集群内可达并带 token 校验
- [ ] 3.2 创建固定槽位 StatefulSet + Headless Service，Pod 使用 EmptyDir 作私有工作区
- [ ] 3.3 实现 Redis 槽位账本：原子占用/归还/租约 TTL，多副本共享一本账
- [ ] 3.4 实现会话归档/恢复：停用写对象存储、激活 stage-in（原型可先用本地 MinIO）
- [ ] 3.5 实现准入：per-user 配额、全局容量、有界等待队列与限流响应
- [ ] 3.6 验证两会话独占不同槽位、工作目录不串、换会话清空、异常槽位重建

## 4. 验证与结论（待实施）

- [ ] 4.1 在本地 K8s 跑通 3.6 的验证项并记录结果
- [ ] 4.2 实测会话切换的归档/恢复开销，评估是否可接受
- [ ] 4.3 给出保留 SharedPvc / 池化替换 / 配置并存三选一建议，附工作量与风险（不使用任务周期措辞）
- [ ] 4.4 运行 `openspec validate research-k8s-pooled-session-isolation --strict`，通过后按用户决定归档或不归档
