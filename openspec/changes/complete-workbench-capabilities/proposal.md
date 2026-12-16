# Change: 补齐智能工作台五类能力链路

## Why

迁移到 BocomAgentFramework SDK 后平台运行态主链路（会话、消息、SSE、工具、编排）已接通，但智能工作台首页建议卡片对应的五类能力（Skill 创建、应用创建、文档处理、数据分析、深度研究）缺少完整可执行闭环：

- `_agent-creator` 启动时仅绑定 `create_agent_app`，无技能/检索/智能体管理工具；`skills=[]`、`tools=[]`、`config.workspace=null`。
- `WORKSPACE_ENABLED=false`，模型没有 Bash/Read/Write 等执行工具；上传统经 `platform_uploads`，与 workspace 沙箱未打通。
- `platform_knowledge_search` 只返回文档元信息，未接平台 FAQ/知识检索；无联网搜索工具。
- 用户私有技能（上传、工作台创建、SkillHub 下载）没有按用户隔离的空间与绑定关系，且缺少运行期注入通道；SkillHub 下载直接写全局技能配置会污染公共技能库。
- 智能体列表/编辑缺少 owner 隔离；平台 `create_agent_app` 创建成员未记录操作人。
- 工作台文档/数据分析/深度研究缺少沙箱隔离、交付产物下载门面与相应方法指引。

## What Changes

- **内置智能体对齐**：启动期对平台受管内置智能体（`_agent-creator`）幂等对齐最新系统提示词、默认公共技能（`skill-creator`、`knowledge-search-connector`）与配置，保留 SDK 管理态记录；受管系统配置不覆盖用户自建智能体。文档处理、数据分析、深度研究的方法规范写入内置提示词，不再伪造无原平台资产的内置技能文件。
- **公私技能分层**：
  - 公共技能继续以 SDK `skill_config` + 共享技能目录为真源，仅由配置种子或 SDK/管理员能力维护；
  - 用户私有技能（上传、工作台创建、SkillHub 下载）按用户隔离保存在平台 `platform_skills`，配套文件与 SKILL.md 同记录保存，不写共享目录与全局 `skill_config`；
  - 私有技能绑定关系保存在平台 `platform_agent_skills`，未进入公共库也能绑定本人智能体并参与本人会话；
  - 本平台不提供私有技能发布/上架到市场的功能，发布到市场属于 SkillHub 自身能力。
- **私有技能运行期注入与工具**：启用 SDK 自定义中间件通道，新增 `private_skills` 中间件按会话用户与智能体把绑定的私有技能注入系统提示词；运行期工具覆盖技能市场列表/内容/下载安装（落到当前用户私有空间）、私有技能创建/查询/删除、公共/私有技能绑定与解绑、知识检索、联网检索、智能体与应用管理。
- **智能体与平台资源 owner 隔离**：平台列表与编辑按 `created_by` 归属操作人，审批人（reviewer）保留管理例外；对话保持开放；运行期工具从会话上下文识别当前用户；`create_agent_app` 创建成员写入操作人并支持成员技能/工具白名单（公共技能写 SDK profile，私有技能写平台绑定）与 workspace 开关，失败回滚清理平台绑定。数据报表（监控总览/趋势）、用量统计、编排、知识库、定时任务、凭证与绑定、操作日志、上传记录/下载、平台 MCP 同样按 owner 隔离，审批人可查看全量。
- **Workspace 沙箱（K8s 优先）**：生产参考原平台使用 K8s Pod 沙箱隔离（通过适配层接入 `agentscope` 的 K8sWorkspace/K8sWorkspaceManager，不改 SDK whl）；本地联调仍可用 `local` 后端；后续改用 SDK `opentrek`/`opentrek_http` 只改配置。上传按会话写入工作区 `inputs`（本地目录或 K8s 沙箱后端），产物清单与下载经统一端口读取 `outputs`，镜像补充文档与数据分析基础库。
- **检索能力**：`platform_knowledge_search` 接入平台知识检索服务（与 FAQ 共用统一检索端口）；新增 `platform_online_search`，以环境配置对接外部搜索服务，未配置时明确提示不可用；深度研究在工作台内按提示词方法 + 检索工具 + workspace 报告产出闭环。
- **规格与测试**：新增能力规格增量与单测覆盖，更新部署文档与配置说明。前端工作台入口本轮不改。用户鉴权沿用老前端与原平台的 `X-User-ID`/`userCode` 等请求头约定（后端按 `encodeURIComponent` 标识还原），沙箱沿用原平台/SDK 的 `K8sWorkspaceManager` 方案。

## Capabilities

### New Capabilities

- `builtin-agent-runtime`：平台受管内置智能体的启动期幂等对齐与运行期平台工具注入契约。
- `skill-service`：公共技能、用户私有技能（按用户隔离存储与绑定）、SkillHub 下载与技能绑定/解绑契约。
- `agent-ownership`：智能体列表/编辑的 owner 隔离与审批人例外、运行期工具会话身份契约。
- `workspace-and-files`：workspace 沙箱（K8s 优先、本地联调可切换）、文件上传入箱与产物清单/下载契约。
- `rag-and-research`：平台知识检索、联网检索与深度研究工作台输出契约。
- `workbench-app-creation`：应用创建工具的成员技能/工具白名单、workspace 配置与操作人归属契约。

### Modified Capabilities

- 无（现有 `migrate-platform-to-bocomagent` 规格基线保持不变，本变更仅增量补充工作台能力）。

## Impact

- **代码**：`src/bocomadp/services/`（`skill_service.py`、`search_service.py`、`upload_service.py`）；`src/bocomadp/products/`（`builtin_agents.py`、`agent_factory.py`、`agent_tools.py`、`agent_manage_tools.py`、`skill_tools.py`、`skillhub.py`、`tools.py`、`operations.py`、`knowledge.py`、`ownership.py`）；`src/bocomadp/routers/agent.py`；`src/bocomadp/adapters/bocomagent/`（K8s workspace 适配、会话上下文、SkillHub 归档下载、workspace 文件端口）；`runtime/main.py`、`runtime/middlewares/private_skills.py`；`runtime/agent_configs/middlewares.yml`、`runtime/agent_configs/skills.yml` 及 `skills/`；`runtime/micro_config/.env.*`；`docker-compose.yml`；`Dockerfile`；平台 MySQL 初始化 SQL（新增 `platform_agent_skills`、`platform_orchestration_owners`）。
- **配置**：新增 `WORKSPACE_ENABLED`、`WORKSPACE_BASEDIR`、`WORKSPACE_BACKEND`（生产默认 `k8s`，本地联调可设 `local`）、`WORKSPACE_ISOLATION`、`ADP_K8S_*`、`ONLINE_SEARCH_API_BASE_URL`、`MIDDLEWARE_ENABLED/MIDDLEWARE_MODULES`（`private_skills`）等；生产切换只需改配置。
- **API**：不改 whl 路由；平台路由在 `products/*` 现有前缀下补齐私有技能工作台入口（列表/详情/删除/上传/装配）。会话消息如需携带附件按 SDK 多模态 `content` 契约（text + `file_url`），后端兼容旧纯文本消息。
- **兼容性**：本地 `local` 后端仅用于联调；生产使用 K8s 沙箱；K8s 配置缺失时启动校验明确告警（`prd` 拒绝）；未配置的外部搜索/对象存储明确降级提示。旧纯文本上传与消息仍可用。
- **风险**：K8s 后端通过适配层包装 SDK workspace 装配（不修改 whl），SDK 升级需回归 `tests/test_sdk_boundary.py` 与 K8s 适配测试；`opentrek_http` 产出与上传依赖 OSS 配置；私有技能正文存于平台库 JSON，需控制单技能体积。
