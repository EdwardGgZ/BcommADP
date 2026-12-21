# Design: 研究并原型验证 K8s 常驻 Pod 池的会话级隔离方案

## Context

BocomADP 以 `bocomagent==1.3.1`、`agentscope==2.0.11` 为固定基线，业务层只通过 `src/bocomadp/adapters/bocomagent` 适配，不改 whl、不改框架运行态与 6 张管理态表。当前 K8s 沙箱已移植原平台 `SharedPvcK8sWorkspaceManager`：per `(user, agent)` 一块 RWX PVC、池化 Pod 按 `hash(session_id) % N` 路由、会话落在 `/workspace/sessions/{sid}` 子目录。该方案跨用户强隔离、同用户跨会话目录软隔离，池 Pod 常驻不随会话启停。

`/home/zhenggong/Design_Agent_Platform` 是另一套已落地实现（详见本文"参照基线"）。用户要求研究：能否在 K8s 上实现类似"常驻不频繁启停 + 会话级隔离"的效果，并先出方案与原型，不推翻现有代码。

## Goals / Non-Goals

### Goals

- 把参考项目的池化隔离机制映射到 K8s 原生语义，形成可评审的落地设计。
- 用本地 Docker Desktop K8s 上的最小原型验证核心行为可行。
- 清晰给出与 SharedPvc 方案的差异、替换代价、风险与建议。
- 从设计上规避参考项目已暴露的安全与多副本缺陷。

### Non-Goals

- 不改生产沙箱实现，不改 `agentscope` 移植代码，不改 SDK whl。
- 不做前端、不做生产流量灰度、不接生产对象存储。
- 不实现参考项目的全部能力（技能注入、MinIO ILM、催答、审批等），原型只覆盖池化隔离核心。

## 参照基线：Design_Agent_Platform 机制事实（证据路径）

证据根目录：`/home/zhenggong/Design_Agent_Platform`。

### 执行体系

- 两套并存：**A. 预暖容器池 WarmPool**（`backend/app/pool/`，aiodocker + HTTP/WS 控制面）为生产路径；**B. OpenHarness 内嵌 sandbox**（`OpenHarness/src/openharness/sandbox/`，docker CLI / srt）默认 `enabled=False`。无 K8s 沙箱。
- 池容器由 backend 进程经 `docker.sock` 调 Docker API 自建自管（`:manager.py:291,420`），不受 compose 管理；容器名前缀 `oh-pool-{0..N-1}`，清理标签 `oh.pool=warm`（`docs/SPLIT_DEPLOYMENT_PLAN_2026-09-22.md:36-40,64-70`）。

### 常驻池 + 单会话独占

- 状态机 `IDLE → ASSIGNING → ACTIVE → RESETTING → IDLE`（`backend/app/pool/manager.py:9-24`）；启动时预热 `WARM_POOL_SIZE`（默认 3）个容器（`:139-177`）。
- 一个容器同一时刻只承载一个会话：容器内 `/activate` 若已 active 返回 409 `pod already active`（`backend/app/pool/agent.py:72,806-808`）。**池大小即全局并发上限**，`effective_max_live_sessions()` 直接返回池大小（`backend/app/pool/admission.py:51-57`）。
- 换会话不是"只切 workdir"，而是"停 oh 进程 → 归档到 MinIO → 清空工作区 → 从 MinIO 恢复 → 起全新 oh 进程"（`agent.py:963-1026` deactivate、`:797-886` activate）。激活/停用半失败一律**重建容器而非退回 IDLE**，防跨会话残留（`manager.py:566-589,635-645`）。

### 隔离与持久化

- 一会话一容器 + 容器私有可写层作工作区：**不挂共享工作区卷**；`/workspaces/{module}/{session_id}` 位于容器私有层（`agent.py:231,843-844`；`docker-compose.yml:184-189`；`manager.py:405-410`）。
- 会话持久化权威源是 MinIO，对象键 `{login_name}/{module}/{session_id}/{filename}`（`agent.py:139-149`；`store/session.py:144-150`）；停用归档、激活 stage-in 恢复（`agent.py:520-621,624-668,694-766`）。
- 路径纵深防御：`_SAFE_ID_RE = ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$` 校验 session/tenant id（`agent.py:84-90,822-830`）；工作区护栏注入系统提示词（`plugins/workspace_guard.py:10-22`）。

### 并发与生命周期

- 四级准入：per-user 配额 → 节点容量 → 驱逐最久空闲会话 → 有界 FIFO 队列（32 个 / 15s，队满或超时 503 + Retry-After），见 `backend/app/pool/admission.py:141-210`；per-user 并发默认 1（`config.py:214`）。
- 同会话串行靠 `LiveSession._busy` 单写入者（`session/live_session.py:62-63`），非 Semaphore。
- 会话级 TTL/驱逐：总生存期 86400s、无活动驱逐 300s、IDLE 宽限 8s（`config.py:112,130,132`）；WS 心跳 30s（`routers/ws.py:496-507`）。容器本身无 TTL，常驻复用。

### 参考项目自己暴露的缺陷（K8s 设计必须规避）

- 池账本"哪个槽被谁占"只在 backend 进程内存（`docs/SPLIT_DEPLOYMENT_PLAN_2026-09-22.md:92-96`），多副本各自为政、互删容器；`shutdown()` 会 remove 全部池容器。
- 控制面 WS 端口 `9200+i` 发布到 `0.0.0.0` 且无鉴权，可直连驱动 agent（`manager.py:412-417`；`docs/CODE_REVIEW_2026-10-08.md:62-69`）。
- `docker.sock` 直通等同宿主 root（`docker-compose.yml:190-191`）。
- 容器参数在创建时固化，改配置不生效、只能重建（`SPLIT_DEPLOYMENT_PLAN...md:59`）。

## K8s 落地设计（拟议）

### 组件映射

| 参考项目机制 | K8s 原生等价 | 说明 |
| --- | --- | --- |
| 预暖 Docker 容器池 `oh-pool-*` | StatefulSet 固定序号 Pod（`pool-0..N-1`）或常驻 Deployment + 槽位注册 | Pod 常驻，不随会话启停；序号稳定便于 DNS 直连 |
| backend 自管容器生命周期 | K8s API 只读/有限写 + 占用标记；Pod 由 StatefulSet 控制器托管 | 消除 `docker.sock` 直通；平台不再自行 create/remove 容器 |
| 容器私有工作区 `/workspaces/{module}/{sid}` | `emptyDir` 挂到 Pod（每 Pod 独立，不跨 Pod 共享） | EmptyDir 随 Pod 生命周期；会话切换清空并重建子目录 |
| 控制面容器名直连 `http://oh-pool-3:{port}` | Headless Service + 稳定 DNS `pool-3.svc` | ClusterIP，不发布 HostPort |
| 会话持久化 MinIO | 复用平台已有对象存储或 S3 兼容端点 | 归档/恢复语义不变；对象键 `{user}/{module}/{sid}/` |
| 进程内槽位账本 `_slots` | Redis 账本（槽位→会话、状态、心跳） | 多副本共享一本账，根治多副本互删/各自为政 |
| per-user 配额 + FIFO 队列 | 准入服务基于 Redis 原子操作 + 有界队列 | 队列满/超时返回 429/503 |
| 网络黑名单（写 settings.json） | NetworkPolicy + 容器安全上下文 | OS/网络级强于应用层黑名单 |
| 容器内 `_active_lock` 单会话 | 槽位 Redis 租约 + Pod 内单会话守卫 | 双保险：集中账本 + Pod 内拒绝并发激活 |

### 会话生命周期（拟议）

1. **准入**：请求带 `user_id / agent_code / session_id` → 查 per-user 配额（默认 1）→ 查全局容量（池大小）→ 查 Redis 槽位账本选 IDLE 槽 → 原子占用（SET NX + 租约 TTL）。
2. **占用/激活**：经 Headless Service DNS 调 Pod 控制面 `activate` → Pod 在 EmptyDir 建 `{module}/{session_id}` 工作目录 → 从对象存储 stage-in 会话归档（若存在）→ 启动 agent 进程。
3. **执行**：请求流通过 Pod 控制面桥接到 agent 进程；同会话串行（会话租约 + Pod 内单写守卫）。
4. **归还**：停用 → agent 进程停止 → 工作区归档到对象存储 → 清空 EmptyDir 会话目录 → 释放 Redis 槽位租约 → 槽位回 IDLE。
5. **异常**：activate/deactivate 半失败 → 标记槽位 DEGRADED，触发 Pod 重建（StatefulSet 滚动重启该序号），不把可疑 Pod 直接回 IDLE，杜绝跨会话残留。
6. **驱逐**：会话无活动超阈值 → 主动走归还流程；WS 心跳不算业务活跃。

### 多副本与数据安全

- 槽位账本、占用状态、队列全部在 Redis，平台多副本共享；任何副本都可安全准入/归还。
- Pod 由 StatefulSet 控制器管理，平台侧不做无授权的自删自创；重建通过 K8s API 且受 RBAC 限制在目标命名空间。
- 控制面只在集群内可达（Headless Service，无 HostPort），并加 token 校验，规避参考项目的无鉴权端口外泄。
- 所有 session_id / user_id 进入路径与对象键前按白名单正则校验，防路径穿越。

### 与现有 SharedPvc 的关系

- 本期不改 `shared_pvc_workspace.py` / `slot_release.py` / `workspace_k8s.py` 的既有装配。
- 原型作为独立目录与独立命名空间运行，不与生产 SharedPvc 共用 PVC/Pod。
- 结论阶段给出三选一建议：保留 SharedPvc / 池化隔离替换 / 配置切换并存，附工作量与风险。

## 原型范围（本地 K8s）

在 `docker-desktop` context（本地已验证 8 节点 Ready）的独立命名空间（如 `adp-pool-proto`）落地：

- 一个最小控制面 Pod（复用平台镜像或轻量镜像）暴露 activate/deactivate/exec 三个内部端点。
- 一个 StatefulSet（2~3 个槽位 Pod）+ Headless Service。
- Redis 账本（复用本地 `bocomadp-redis`）与对象存储（可先用 MinIO 本地实例或简化为本地持久卷）。
- 一个原型验证脚本/测试：证明两会话可占用不同槽、工作目录不串、停用后恢复、第三会话触发准入排队/拒绝。

## 风险与开放问题

- 会话切换的归档/恢复 I/O 是否可接受（参考项目每次切换都有一次 MinIO 往返）——需在原型中实测。
- 与 SDK workspace 工具链（Bash/Read/Write 经 toolkit 闭包）的对接方式：SDK 读写仍在沙箱内，无需改 SDK；云存储操作放在会话边界（见 7.4），原型验证挂点调用顺序即可。
- 对象存储依赖：生产是否允许新增/复用 S3 端点，需产品确认。
- RBAC 与网络策略在生产集群的落地约束。

## 7. 会话粘滞 + 无状态沙箱复用

### 7.1 目标模型

同一用户的会话在短时间内集中在一个容器；闲置超过阈值或会话关闭后，容器恢复初始状态并立即分配给其他用户；会话数据与项目产物外置到对象存储，切换用户时按会话取回指定文件。容器工作区只作运行时缓存，对象存储是会话数据的权威源。

容器内有三类残留面——会话工作目录、agent 进程与网关进程状态、环境变量/临时文件。跨用户复用必须靠强制的清空/重建闸门（见 7.5）保证不串数据，而非仅靠"取指定文件"。

### 7.2 双阶段复用：粘滞窗口 + 跨用户归还

槽位账本除占用状态外，增加 `owner_user`、`session_ids`、粘滞截止时间。复用分两个阶段：

- **粘滞阶段**：同一用户的新会话在粘滞窗口内命中原槽位，直接复用已 stage-in 的工作区，不产生对象存储往返；该用户多个会话共享同一容器，仍按 `session_id` 分目录隔离。
- **归还阶段**：满足以下任一条件即触发归还——(a) 新会话属于不同用户；(b) 槽位空闲超过 `sticky_idle_ttl`；(c) 会话被主动删除/关闭；(d) 进程异常。归还包括：stage-out 归档当前会话 → 清空会话工作目录 → 停 agent/网关进程 → 槽位转 IDLE，随后才允许分配给新用户。

粘滞窗口把"同用户多会话归拢到一个容器"与"跨用户即时复用"统一起来：窗口内零 I/O，窗口边界才付一次归档/恢复开销。

### 7.3 数据流与对象键设计

集中存储作为会话数据的权威源，容器工作区只作运行时缓存：

- 对象键：`{tenant}/{agent_code}/{user_code}/{session_id}/...`（保留会话原始相对路径），产物单列 `{tenant}/{agent_code}/{user_code}/{session_id}/outputs/...`。`tenant` 预留多租户隔离。
- 目录与技能分离：`skills/.mcp` 是 agent 级配置资产，走独立的 agent 共享卷只读挂载，不进入会话归档、不随归还清空；会话归档只覆盖 `sessions/{sid}/` 工作区。
- stage-in（激活）：从对象存储按会话键下载工作区文件到 Pod 私有 EmptyDir 的 `/workspace/sessions/{sid}/`；无归档则建空目录。
- stage-out（归还）：把该会话工作区增量上传回对象存储，记录对象版本（etag/校验和），成功后才允许清空本地目录。
- 附件上传：平台已有 `oss2` 依赖与 `oss_configured()`（`runtime_config.py:69`、`upload_service.py:87`），但仅用于多模态附件，且绑定阿里云 OSS SDK。会话归档抽象 `SessionArchiveStore` 端口（put/get/list/delete/delete_prefix），**当前生产使用 MinIO（S3 兼容，boto3）**，**后续迁移行内 OSS 时另作端口实现**——会话生命周期代码不绑定具体实现。MinIO 已作为正式 compose 服务与生产依赖接入（`deploy/docker-compose.yml`、`pyproject.toml`、`deploy/.env.prd`）。

### 7.4 SDK 1.3.1 对接（云存储操作放在会话边界，SDK 无需改）

SDK 的读写本来就发生在沙箱内——Bash/Read/Write 经 toolkit 闭包直接读写容器路径，`get_workspace` 返回的 workspace 持有 `workdir`。**这一点不需要改变**。云存储操作放在沙箱外的会话生命周期边界即可：会话激活前先从对象存储把该会话文件拉进沙箱（stage-in），归还时再推回对象存储并清空（stage-out）。SDK 全程只看到容器内普通文件路径，无感知、不改 whl。

挂接点沿用现有适配层，不新增 SDK 内部钩子：

- `get_k8s_workspace` 是 workspace 获取入口：在返回 workspace 之前调 stage-in（按 user/session 键恢复文件到 `workdir`）；命中粘滞槽位时跳过。
- `SlotReleaseMiddleware.on_reply` 的 finally 是 run 结束点：run 结束只复位活跃标记；真正 stage-out 落在会话归还流程（会话删除钩子 / 槽位超时 / 跨用户切换），由适配层统一触发。
- `workspace_files.py` 的上传/产物接口（write_input/list_outputs/read_output）也经 `get_k8s_workspace` 拿 workdir——stage-in 之后这些接口自然读到恢复的文件，无需改 SDK。

工程约束（非架构难题）：stage-in 必须在 workspace 工具第一次被使用之前完成——由于 `get_k8s_workspace` 是 toolkit 构造 workspace 的同一入口，把 stage-in 放在它返回前即可保证时序；stage-out 必须在最后一个 run 结束之后。原型需验证的是这两个挂点的实际调用顺序，而非设计新的 SDK 接口。

### 7.5 不串数据的强制闸门

"恢复初始状态"必须做到可证明的干净，否则跨用户串数据。归还流程按序执行，任一步失败即终止分配：

1. stage-out 成功并落对象版本；
2. 停止该槽位上的 agent 进程、关闭网关（`SlotReleaseMiddleware` 已保证 run 结束复位活跃标记）；
3. 清空 Pod 私有 EmptyDir 的会话工作目录（不只删文件，需确认目录为空）；
4. 槽位账本原子写回 IDLE 并清除 owner_user/session_ids。

异常语义：任一步失败或超时，槽位标记 DEGRADED，不回 IDLE；由 StatefulSet 滚动重建对应序号 Pod（EmptyDir 随 Pod 销毁，彻底清空），重建成功后才回 IDLE。这样即使某用户写入了恶意/残留文件，也不会带给下一个用户。

### 7.6 数据位置

- 会话文件与产物在对象存储（权威源），容器 EmptyDir 是临时缓存。
- skills/.mcp 在 agent 共享卷（agent 级），不随会话归档、不随归还清空。
- 历史会话补一次 stage-out 建立归档基线；迁移只搬 `sessions/{sid}/` 工作区与产物。

### 7.7 I/O 成本

- 粘滞窗口内同用户会话：零对象存储往返。
- 跨用户切换或窗口到期：一次 stage-out + 一次 stage-in，成本随工作区文件量与产物大小增长，须在原型实测吞吐与延迟。
- 大产物：增量上传与对象版本比对，避免每次全量重传；原型可先全量。
- 对象存储通过 `SessionArchiveStore` 抽象隔离，当前生产用 MinIO、后续迁移行内 OSS，会话生命周期代码不绑定具体实现。

### 7.8 本期范围

本期是研究变更，不改 SDK whl；核心机制与通用接入层已落到适配层并由开关控制（默认关闭），关闭时现有生产路径逐字节不变。本地 Docker 闭环已验证；K8s 控制面与真实集群测试留到内网环境。结论阶段给出保留 SharedPvc / 池化替换 / 配置并存三选一建议及工作量与风险。

## 8. 通用接入层实现（会话粘滞 + 无状态沙箱归还复用）

### 8.1 组件与命名（后端无关）

- `src/bocomadp/adapters/bocomagent/session_slot/session_archive.py`：`SessionArchiveStore` 端口 + `LocalDirArchiveStore` / `S3ArchiveStore`；对象键 `tenant/agent/user/session`，路径片段白名单防穿越。
- `src/bocomadp/adapters/bocomagent/session_slot/slot_pool.py`：`SlotPool` 管槽位粘滞、归还、DEGRADED 闸门与超时 sweep；文件搬运经 `on_stage_out`/`on_clear_session` 钩子委托接入层，槽位本地目录仅作宿主/原型兜底。
- `src/bocomadp/adapters/bocomagent/session_slot/session_slot_workspace.py`：通用接入层 `SessionSlotWorkspace`，在会话边界编排 stage-in/out 与槽位复用。命名、配置前缀（`ADP_SESSION_SLOT_`）、类/函数名均不绑定 K8s 或 Docker。

### 8.2 挂点（沿用现有适配层，不新增 SDK 钩子）

- stage-in：`get_k8s_workspace`（`workspace_k8s.py`）返回 workspace 前经 `SessionSlotWorkspace.get_workspace` 占槽位并恢复会话文件；SDK 工具第一次读写前数据就位。同一会话再次获取 workspace（附件/产物接口）跳过恢复，避免覆盖运行期未归档的新产物。
- stage-out：`chat_concurrency_guard.py` 会话删除成功后调用 `release_session_slot`，触发 `SlotPool.release` 归档 + 清空会话子树 + 槽位转 IDLE。另有超时 sweep 兜底。
- 关闭：`WorkspacePrewarmStartup.shutdown` 调 `close_session_slot_workspace` 停后台回收任务。
- 开关：`ADP_SESSION_SLOT_ENABLED`（默认关闭）；关闭时 `get_session_slot_workspace` 返回 None，上述挂点全部 no-op，走原有 `user::owner` 隔离路径。

### 8.3 槽位到容器的映射

两个后端 manager 的 `get_workspace` 接受成对可选参数 `physical_owner` / `workspace_root`（必须同时给定或同时省略）：

- 本地 Docker：以槽位键派生稳定 `pool_hash`，一个槽位一个固定容器，把槽位宿主目录绑定挂载到 `/workspace`（`physical_owner or workspace_root` 覆盖用户级默认物理键）；跨用户切换只清空 `sessions/{sid}` 子树，容器与挂载源复用，`shared/`（skills/.mcp）不在归还清空范围。
- K8s：以槽位键作为 `physical_owner` 派生会话 PVC 与池 Pod 归属（`workspace_root` 参数保留但不额外处理，K8s 工作区根由 PVC 承担）；接口与本地 Docker 一致。
- 关闭槽位模式时两后端仍走 `physical_owner_key(user_id, owner)` 的用户级隔离，行为不变。

### 8.4 验证边界（诚实记录）

- 本地 Docker：归档字节流经沙箱 backend 双向搬运（见下条），宿主目录仅作绑定挂载源与兜底；会话子树**清空**经 `on_clear_session` 钩子交给沙箱 backend 在容器内 `rm -rf`——容器内 root 写入的 `outputs/` 等文件宿主无权删除。workspace 已被 SDK 关闭时按 workspace_id 经 manager 重新激活同一槽位容器再搬运，失败转 DEGRADED 不复用。单测覆盖粘滞同槽位、跨用户隔离、关闭即归还、同槽位跨用户复用不串数据、归档恢复、重复获取不覆盖产物（fake manager + fake docker）。真实 Docker daemon（镜像 `bocomadp-k8s-workspace:local`）独立 scope 跑通 9 项闭环。
- MinIO 生产接入：真实 MinIO（S3 兼容）跑通 `S3ArchiveStore` 的 put/get/list/delete/delete_prefix，并在真实 Docker + 真实 MinIO 上跑通"容器内 root 建文件 → stage-out 归档到 MinIO → 经后端清空 → stage-in 恢复 → 同槽位跨用户复用不串数据"5 项闭环。MinIO 为当前生产对象存储，boto3 为生产依赖，compose 提供 minio 服务与 healthcheck。
- 后端无关搬运：stage-in/out 的文件搬运已全部端口化——`SlotPool` 通过 `on_stage_out` 钩子委托接入层，接入层经 workspace backend 在沙箱内 `list_dir(recursive=True)` / `read_file` / `write_file` 双向搬运；清空经 `on_clear_session` 钩子经 backend `delete_path`。workspace 已被 SDK 关闭时按 workspace_id 经 manager 重新激活同一槽位容器再搬运。因此 K8s（工作区在 Pod 的 PVC/EmptyDir、宿主不可见）与本地 Docker 走同一套 backend 搬运路径，不再依赖宿主目录可见性；宿主目录仅作本地 Docker 的绑定挂载源与原型/兜底路径。沙箱 backend 搬运由"宿主目录始终为空、文件只在沙箱内"的 fake 测试双向验证（stage-out 读到沙箱文件、stage-in 恢复到沙箱），并在真实 Docker+MinIO 上跑通。真实 K8s 集群端到端仍留待内网集群测试，不在本期宣称已验证。

### 8.5 生产部署定位（临时态）

- 对象存储：当前生产用 MinIO（S3 兼容），后续迁移行内 OSS，只换 `SessionArchiveStore` 实现与端点配置。
- 沙箱后端：当前生产临时用 Docker 池（`local_docker`），后续迁移 K8s。`config.py` 对生产 `local_docker` 由硬拒绝改为**允许但强告警**——docker.sock 等同宿主 root，迁移前须确认该风险已被隔离；AGENTS.md 的安全红线不因临时态移除。
