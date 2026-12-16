# Design: 补齐智能工作台五类能力链路

## Context

平台以 `bocomagent==1.3.1`、`agentscope==2.0.11` 为固定基线，通过 `src/bocomadp/adapters/bocomagent` 端口适配 SDK，不改 whl 路由、中间件、装配时序与 6 张管理态表结构。工作台五类链路当前缺少工具、workspace 沙箱、检索、私有技能隔离与 owner 约束。

SDK 1.3.1 已核实的事实：

- Workspace 由 `settings.WORKSPACE_ENABLED` 与 Agent `config_json.workspace`（`WorkspaceSpec(enabled, backend, isolation, options)`）共同决定；SDK `parse_workspace_spec` 仅接受 `local | docker | e2b | opentrek | opentrek_http`，没有 K8s 后端；`build_workspace_toolkit` 按 backend 分派 `as_workspace_backend(local/docker/e2b)`、`opentrek`、`opentrek_http`。
- `agentscope 2.0.11` 原生提供 `agentscope.workspace.K8sWorkspace` 与 `agentscope.app.workspace_manager.K8sWorkspaceManager`（含隔离策略、TTL、sweep），`K8sWorkspace.list_tools()` 提供 Bash/Edit/Glob/Grep/Read/Write 六个工具；原平台还通过 `k8s_exec_patch` 修复 k3s exec 关闭握手。
- SDK 技能配置为全局 `skill_config` + `skill_dir`；`AgentService`/manage profile 的 `skills` 列表要求技能编码存在于全局 `skill_config`，因此用户私有技能不能直接写入 SDK profile。
- SDK 中间件唯一通道为 `MIDDLEWARE_ENABLED=true`、`MIDDLEWARE_MODULES=模块:build` 与 `runtime/agent_configs/middlewares.yml`；`MiddlewareContext(agent_code, instance_name, user_id, session_id, ...)` 每轮对话按用户/会话构建，`MiddlewareBase.on_system_prompt(agent, current_prompt) -> str` 为异步变换钩子。
- SDK 会话上下文 `common.core.session_context.get_session_params()` 在 gateway 请求入口写入服务端权威 `user_id` / `session_id`，运行期工具可通过 ContextVar 读取。
- `POST /api/manage/agents` 等以 `X-User-ID` 写 `created_by`，manage 列表/详情本身不做 owner 过滤；`GET /api/sessions/{id}/outputs` 只支持 `opentrek/opentrek_http`。
- 运行期工具注册经 `runtime_control.register_tool(name, func, description=, json_schema=, agent_codes=)`，平台封装为 `RuntimeToolsPort`。
- `GET /api/sessions/{id}/outputs` 与下载仅支持 `opentrek/opentrek_http`；`multimodal/upload` 依赖 OSS。
- 知识链路中 `products/knowledge.py` 走 FAQ `searchKBAsync`，`platform_knowledge_search` 原先只返回文档元信息。

平台既有约定：

- 内部统一 snake_case 契约，只有在外部读取边界经 `camel_keys`/转换一次；只使用 `agent_code`/`agentCode`。
- 不做补丁式开发：不新增兼容路由、不塞防御性双读、不把关联关系拼进 payload。
- 不引入多余字段；SkillHub/行内生产连通性以生产部署为准，生产验收由用户手动执行。

## Goals / Non-Goals

**Goals**

1. 工作台五类能力在工作台对话中可闭环执行并产出结果（技能创建/绑定、应用创建配置、文档/数据文件产出与下载、检索与研究报告）。
2. 所有新增能力通过 SDK 允许扩展点（`agent_configs/`、`runtime/`、`src/bocomadp/`、运行期工具注册、适配层、配置开关）接入，不修改 whl。
3. 本地联调与生产切换只改配置，不写分支代码。
4. 技能分层单一真源：公共技能在 SDK `skill_config` + 共享目录；用户私有技能在平台按用户隔离存储与绑定，二者不互相复制。
5. 智能体保持「列表/编辑按 owner，对话可开放」语义。

**Non-Goals**

1. 不修改前端（`/home/zhenggong/agent_platform`），入口与交互由前端后续按契约适配。
2. 不实现外部独立深度研究前端（`Bocomm_DeepResearch`）的对话参数注入与外部服务对接。
3. 不实现 TTS、渠道 Channel、真实行内基础设施联调。
4. **不提供私有技能发布/上架到市场的功能**：发布到市场属于 SkillHub 自身能力，与本平台无关。
5. 不新增兼容层或对旧 API 做双读。

## Decisions

### D1：内置智能体启动期对齐

- **Decision**：`builtin_agents.ensure_builtin_agents()` 对受管内置智能体采用幂等对齐：已存在记录时更新最新 `system_prompt`、默认公共技能绑定与 workspace 配置；用户自建智能体不纳入本流程。默认公共技能为仓库已有的 `skill-creator`、`knowledge-search-connector`。
- **Rationale**：`_agent-creator` 旧记录会持续使用旧提示词且缺少新工具/workspace。文档处理、数据分析、深度研究的方法规范写入系统提示词；不自造无原平台资产的内置技能文件。

### D2：公私技能分层与私有存储

- **Decision**：
  - 公共技能：真源为 SDK `skill_config` + 共享 `skill_dir`，平台只做查询/删除/经 profile 绑定，不提供私有技能搬运到公共库的写入接口。
  - 私有技能：保存在平台 `platform_skills`（`user_id + name(skill_code)` 唯一），payload 保存 `markdown`（SKILL.md）与 `files`（相对路径 → base64）；读取时按用户隔离校验；同名与公共技能编码冲突时明确 409。
  - 私有绑定：关系表 `platform_agent_skills`（`agent_code + skill_code` 唯一，`user_id` 记录归属），独立于业务 payload，不塞进技能或智能体配置。
  - 写入入口（`/api/workspace/skill/upload`、`platform_create_skill`、`platform_install_skill`、SkillHub 卡片安装）一律落当前用户私有空间，要求 agent owner == skill owner == 当前用户。
  - SkillHub 下载：通过适配层复用 SDK `JiaoXinSkillHub` 令牌与下载客户端取归档字节，不调用 SDK 全局安装接口，由平台解析归档后存入用户私有空间。
- **Rationale**：SDK 全局 `skill_config` 无法按用户隔离且 profile 校验强制技能必须全局存在；平台侧私有空间与绑定表可满足“未发布也能绑定本人智能体并参与对话”，同时避免污染公共库。

### D3：私有技能运行期注入

- **Decision**：
  - 新增 `runtime/middlewares/private_skills.py`（`MIDDLEWARE_NAME=private_skills`），在 `on_system_prompt` 中按 `MiddlewareContext.user_id` 与 `agent_code` 读取该用户绑定到该智能体的私有技能，追加到系统提示词；未命中或读取异常不阻断对话。
  - 运行期工具提供 `platform_list_skills`、`platform_get_skill`（返回私有 SKILL.md 与配套文件），模型需要使用脚本/参考资料时可按提示读取并写入工作区。
  - `_agent-creator` 通过运行期工具 `platform_bind_skill` 绑定/解绑；公共技能走 SDK profile，私有技能走平台绑定表。
- **Rationale**：私有技能不在 SDK 全局技能快照里，SDK 原生 prompt 注入无法感知；自定义中间件是 SDK 明确允许的扩展点且按请求身份装配，不需要改 whl。私有技能只对“本人 + 本人绑定的智能体”生效，避免跨用户泄露。

### D4：K8s 沙箱优先（后续可切 SDK OpenTrek）

- **Decision**：
  - 生产配置（`.env.sit` 默认）使用 `WORKSPACE_BACKEND=k8s`；本地无集群的 compose 联调默认 `local`。配置项沿用 `ADP_K8S_*`（KUBECONFIG、NAMESPACE、IMAGE、IMAGE_PULL_POLICY、RESOURCES_*、STORAGE_CLASS、STORAGE_SIZE、DELETE_PVC_ON_CLOSE、TTL、SWEEP_INTERVAL、EXTRA_PIP）。
  - 适配层 `workspace_k8s.py` 在不修改 whl 的前提下：扩展 SDK `workspace_spec` 合法后端集合接受 `k8s`；包装 `workspace_toolkit.build_workspace_toolkit`，对 `k8s` 以后端替换方式走 SDK 同一套 toolkit 装配（技能部署、工具注册、目录提示复用 SDK 实现），后端实例来自 `K8sWorkspaceManager`（按 `derive_workspace_id` 稳定复用会话工作区）；同时应用原平台 `k8s_exec_patch` 修复 k3s exec 关闭握手。
  - 后续改用 SDK 原生 `opentrek`/`opentrek_http` 时仅移除该适配、改 `WORKSPACE_BACKEND` 与相应配置。
- **Rationale**：SDK 1.3.1 无 K8s 后端，而用户要求现阶段先按原平台使用 K8s 沙箱隔离；适配层集中封装 SDK 升级需回归的部分，业务代码与 tool 装配不变。用户身份直接沿用老前端与原平台的 `X-User-ID` / `userCode` / `guwpToken` 请求头约定，不另建登录体系；沙箱复用原平台同源的 `K8sWorkspaceManager` 与 `k8s_exec_patch`，后续可切换 SDK 原生 `opentrek`。

### D5：文件上传入箱与产物门面

- **Decision**：
  - `WorkspaceFilesPort` 统一承接 `write_input` / `list_outputs` / `read_output`：`local` 后端复用 SDK `derive_workdir` 目录规则；`k8s` 后端经 `K8sWorkspace` 后端 `write_file`/`list_dir`/`read_file`；`opentrek_http` 由 SDK 原生附件入箱与 `outputs` 路由承接。
  - 上传：`UploadService` 在本地存储与 OSS 分支完成后，按会话调用 `write_input` 将附件落到工作区 `inputs/`；OSS 配置时仍可同时走 SDK 原生多模态上传（`file_url` + `fetch_attachment_to_sandbox`）。会话消息按 SDK 多模态 `content` 契约（text + `file_url`），无附件时保持纯文本。
  - 产物：平台 `/api/workspace/files` 门面先尝试 SDK 原生 `sessions/{id}/outputs`；SDK 返回不支持/未找到时回落 `WorkspaceFilesPort.list_outputs/read_output`，统一返回结构。
- **Rationale**：SDK 1.3.1 本地与 K8s 后端缺少入箱/产物接口，平台在端口层补适配（不改 whl），生产 `opentrek_http` 继续使用原生路径。

### D6：统一检索端口

- **Decision**：`SearchService` 作为知识检索唯一入口，封装 FAQ `searchKBAsync` 与知识库检索；`platform_knowledge_search` 与知识库检索路由复用该服务返回命中片段与来源。新增 `platform_online_search`，通过 `ONLINE_SEARCH_API_BASE_URL` 等环境配置调用外部搜索服务，未配置时返回明确不可用提示而非异常。
- **Rationale**：现有 `platform_knowledge_search` 仅元信息无法支撑问答与深度研究；检索逻辑复用避免路由与工具两套实现。

### D7：深度研究在工作台内闭环

- **Decision**：深度研究由 `_agent-creator` 内置系统提示词中的研究方法规范 + 知识检索/联网检索工具 + workspace 报告产出实现，报告落 `outputs/` 可下载；不伪造 `deep-research` 内置技能文件。外部独立深度研究前端如需研究配置注入，走平台自定义中间件通道作为独立对接项；SDK `MessageCreate` 无 `custom_params`，不在本变更内新增参数透传。
- **Rationale**：不修改 whl 消息契约，也不把场景专用逻辑写入框架层；工作台内闭环无需外部前端即可验收。

### D8：应用创建增强与 owner 归属

- **Decision**：`create_agent_app` 从会话上下文识别当前用户并作为 `operator` 创建成员、写入 orchestration；成员技能白名单拆分为公共技能（写 SDK profile `skills`）与当前用户私有技能（写平台绑定表），失败回滚删除成员与平台绑定；成员 workspace 开关按平台 `workspace_config` 写入，未声明时使用平台默认。补充 `list_agents/get_agent/update_agent/list_tools_for_agent/set_agent_tools` 查询/维护运行期工具，写操作按当前会话用户做 owner 校验。
- **Rationale**：工作台应用创建需一次性产出可用且归属清晰的智能体，白名单与 workspace 属于 Agent profile 标准配置，私有技能关系走平台绑定表，不引入平台私有字段到 SDK profile。

### D9：智能体与平台资源 owner 隔离

- **Decision**：平台智能体列表只返回当前用户（`created_by`）的智能体；详情、profile、技能/工具绑定、更新、复制源、场景/版本记录与删除要求当前用户为 owner；审批人（reviewer 角色）保留管理例外（列表可看全量、编辑允许）。对话接口保持开放。运行期工具从 `SessionContextPort` 读取当前用户执行同样的 owner 校验；`delete_agent`/回滚清理 `platform_agent_skills` 绑定。
- **扩展口径**：数据报表的监控总览/趋势仅统计当前用户的智能体及其会话，用量记录与本地上传记录按当前用户过滤；编排以 `platform_orchestration_owners` 记录 `intent_type -> user_id` 归属，创建/列表/详情/更新/删除均校验 owner；知识库、定时任务、凭证（含场景凭证复用）、Agent 凭证绑定、操作日志、上传记录/下载、平台 MCP 统一用 `ownership.py` 的 `request_scope` / `visible_owner` / `require_record` 做 owner 隔离，审批人可看全量。身份头读取统一还原前端 `encodeURIComponent` 编码。
- **Rationale**：对齐原平台“列表/编辑按 owner，对话可开放”的语义，避免跨用户查看、修改或借用他人资源；运行期工具代表会话用户操作，不能用固定管理员身份。

### D10：配置校验与启动日志

- **Decision**：`PlatformSettings.validate()` 对 `local` 后端给出仅联调告警（`prd` 拒绝），对 `k8s` 缺少 `ADP_K8S_KUBECONFIG` 给出告警（`prd` 拒绝），对未配置联网检索给出降级提示；运行时启动日志输出。
- **Rationale**：本地与生产只改配置，错误配置尽早暴露。

## Risks / Trade-offs

- K8s 适配通过适配层包装 SDK workspace 装配：SDK 升级时需回归 `workspace_k8s`、`test_bocomadp_k8s_workspace.py` 与 `tests/test_sdk_boundary.py`；未修改 whl。
- 本地无 K8s 集群：`k8s` 真实集群路径无法在本地容器冒烟，使用配置与假后端单测覆盖；生产验收由用户按部署环境执行。
- `local` 后端无容器隔离：仅本地联调，`prd` 配置拒绝。
- `opentrek_http` 依赖 OSS：本地无 OSS 时上传/入箱走平台受管服务，生产走原生；两路径返回结构统一。
- 私有技能正文与文件保存在 `platform_skills.payload`（JSON/base64）：单个技能体积需控制，避免超大技能包撑大行数据。
- 私有技能只对“本人 + 本人绑定的智能体”注入，其他用户与智能体对话时不加载，跨用户使用需使用公共技能或 SkillHub 市场能力。

## Migration

1. 环境与配置：补 `WORKSPACE_*` / `ADP_K8S_*` / `ONLINE_SEARCH_*` 环境变量、中间件通道与镜像依赖；平台 MySQL 补 `platform_agent_skills`、`platform_orchestration_owners` 表。
2. 内置智能体对齐与运行期工具注入。
3. `SkillService` 公私分层重做（平台私有存储与绑定、SkillHub 归档落私有）；私有技能中间件。
4. Workspace K8s 适配、文件上传入箱与产物门面。
5. 知识/联网检索与深度研究工作台闭环。
6. 应用创建增强与智能体/报表/平台资源 owner 隔离、测试与文档，最后 `openspec validate --strict` 并归档。
