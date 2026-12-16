# Tasks: 补齐智能工作台五类能力链路

## 1. 环境配置与基础边界

- [x] 1.1 在 `docker-compose.yml` 与 `runtime/micro_config/.env.*` 增加 `WORKSPACE_ENABLED`、`WORKSPACE_BASEDIR`、`WORKSPACE_BACKEND`、`WORKSPACE_ISOLATION`、`ADP_K8S_*`、`ONLINE_SEARCH_API_BASE_URL` 等配置项，写明生产 k8s / 本地 local / 后续 opentrek_http 切换
- [x] 1.2 在平台镜像补齐文档与数据分析基础库（`python-docx`、`openpyxl`、`python-pptx`、`reportlab`、`pandas`、`matplotlib`）并保证离线/私有源构建路径
- [x] 1.3 增加配置校验/日志：`local` 后端仅联调（`prd` 拒绝）、`k8s` 缺少 kubeconfig 告警（`prd` 拒绝）；未配置检索服务明确提示
- [x] 1.4 平台存储增加 `platform_agent_skills` 绑定表（DDL 与 `deploy/mysql/init/002-platform-products.sql`）

## 2. 内置智能体对齐与运行期工具

- [x] 2.1 `builtin_agents.ensure_builtin_agents()` 对受管内置智能体幂等对齐最新 `system_prompt`、默认公共技能与 workspace 配置，不覆盖用户自建智能体
- [x] 2.2 `_agent-creator` 内置配置写入默认 workspace 块与公共技能绑定（`skill-creator`、`knowledge-search-connector`）
- [x] 2.3 抽出运行期平台工具注册模块，经 `RuntimeToolsPort` 为 `_agent-creator` 注入技能、检索、应用创建与智能体管理工具
- [x] 2.4 单测覆盖内置智能体对齐幂等性与运行期工具注册绑定

## 3. Skill 服务收敛与私有技能

- [x] 3.1 重构 `SkillService`：公共技能查询/删除与 SDK profile 绑定、私有技能按用户存储（`platform_skills`）与绑定（`platform_agent_skills`）、SkillHub 归档下载落私有空间
- [x] 3.2 上传、工作台创建与 SkillHub 下载全部落当前用户私有空间，不写共享 `skill_dir` 与 SDK `skill_config`；同名/公共编码冲突明确报错
- [x] 3.3 `products/tools.py`、`products/skillhub.py` 路由改为调用 `SkillService`，私有技能路由按当前用户隔离；不提供私有技能发布/上架接口（属于 SkillHub 能力）
- [x] 3.4 新增/更新运行期技能工具：`platform_list_skill_hub`、`platform_get_skill_hub`、`platform_install_skill`、`platform_create_skill`、`platform_list_skills`、`platform_get_skill`、`platform_bind_skill`
- [x] 3.5 新增 `runtime/middlewares/private_skills.py` 并在 `middlewares.yml`、`.env.*` 启用中间件通道，按会话用户与智能体注入已绑定私有技能提示词
- [x] 3.6 整理内置公共技能资产：保留仓库已有技能与 `skill-creator`，移除无原平台资产的自建 `doc-processing`/`data-analysis`/`deep-research`
- [x] 3.7 单测覆盖私有技能隔离、绑定 owner 校验、SkillHub 落私有、中间件注入与无发布入口

## 4. Workspace（K8s 优先）、文件上传与产物

- [x] 4.1 适配层实现 K8s 沙箱接入：扩展 SDK workspace 后端接受 `k8s`，包装 workspace toolkit 后端获取为 `K8sWorkspaceManager`，应用 `k8s_exec_patch`，不改 SDK whl
- [x] 4.2 平台受管上传服务：会话附件通过统一 `WorkspaceFilesPort.write_input` 落到 workspace `inputs`（本地目录或 K8s 沙箱），消息按 SDK 多模态 `content` 契约传递并兼容旧纯文本消息
- [x] 4.3 生产配置 OSS 时走 SDK 原生 `multimodal/upload` 与 `fetch_attachment_to_sandbox`，与平台上传路径共用统一入口
- [x] 4.4 `products/operations.py` `/api/workspace/files` 门面优先走 SDK 原生 `outputs`，`local`/`k8s` 回落统一端口 `list_outputs/read_output`，对外返回结构一致
- [x] 4.5 单测覆盖上传落盘、产物清单/下载门面、K8s 后端配置与文件读写适配

## 5. 检索与深度研究工作台

- [x] 5.1 抽出 `SearchService` 封装 FAQ 检索与知识库检索，`platform_knowledge_search` 接入返回命中片段与来源
- [x] 5.2 新增 `platform_online_search` 并接入 `ONLINE_SEARCH_API_BASE_URL`，未配置明确降级提示
- [x] 5.3 深度研究方法规范写入 `_agent-creator` 系统提示词，结合检索工具与 workspace `outputs/` 产出报告
- [x] 5.4 为外部独立深度研究前端记录独立对接项（自定义中间件通道），不在本变更内改动 SDK 消息契约
- [x] 5.5 单测覆盖检索服务、联网检索降级与深度研究能力提示

## 6. 应用创建增强与 owner 隔离

- [x] 6.1 `create_agent_app` 从会话上下文识别操作人并写入成员 `created_by` 与 orchestration；成员技能白名单拆分为公共（manage profile）与私有（平台绑定），工具白名单与 workspace 开关经 manage profile 写入，失败回滚清理成员与平台绑定
- [x] 6.2 补充 `list_agents`、`get_agent`、`update_agent`、`list_tools_for_agent`、`set_agent_tools` 运行期工具并按会话用户做 owner 校验
- [x] 6.3 平台智能体路由按 owner 隔离（列表/详情/编辑/绑定/复制/删除），审批人 reviewer 例外，对话开放；删除与回滚清理平台私有技能绑定
- [x] 6.4 单测覆盖应用创建参数、回滚、owner 隔离与运行期工具

## 8. 报表与平台资源 owner 隔离补齐

- [x] 8.1 身份头读取统一还原前端 `encodeURIComponent` 编码；`ownership.py` 补齐列表过滤与资源读取校验公共能力
- [x] 8.2 编排增加 `platform_orchestration_owners` 归属表并隔离列表/详情/创建/更新/删除；监控总览/趋势与用量统计按 owner 过滤
- [x] 8.3 知识库、定时任务、凭证与场景凭证、Agent 凭证绑定、操作日志、上传记录/下载、平台 MCP 按 owner 隔离；智能体场景码与版本记录校验 owner
- [x] 8.4 补充 owner 隔离单测并更新 openspec 规格与部署说明

## 7. 验证与归档

- [x] 7.1 运行全量 pytest 与 `openspec validate complete-workbench-capabilities --strict`
- [x] 7.2 容器启动冒烟：验证中间件通道与 `_agent-creator` 配置对齐、workspace 工具可用、私有技能链路与工作台能力可执行
- [x] 7.3 更新部署与配置说明（本地联调、生产 k8s 沙箱、外部搜索/OSS 配置、私有技能与 owner 隔离）
- [ ] 7.4 经用户确认后归档变更到主规格
