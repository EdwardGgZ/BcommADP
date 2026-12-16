# Workspace 与文件链路规格增量

## ADDED Requirements

### Requirement: Workspace 沙箱与后端切换

平台 MUST 通过配置启用 workspace 能力，并在内置智能体配置中声明 workspace 块；生产默认使用 K8s 沙箱隔离（通过适配层接入 agentscope K8sWorkspace/K8sWorkspaceManager，不修改 SDK whl），本地联调可使用 `local` 后端与 `session` 隔离，后续可仅改配置切换为 SDK `opentrek_http`。

#### Scenario: K8s 沙箱配置与装配

- **GIVEN** 平台以 `WORKSPACE_ENABLED=true`、`WORKSPACE_BACKEND=k8s` 与 `ADP_K8S_KUBECONFIG` 启动
- **WHEN** Agent 配置声明 `workspace.backend = k8s`
- **THEN** 配置校验 MUST 接受 `k8s` 后端并保留该配置
- **AND** 运行期 MUST 通过 K8s 沙箱创建/复用工作区并暴露沙箱文件与命令工具

#### Scenario: K8s 配置缺失提示

- **GIVEN** 平台配置 `WORKSPACE_BACKEND=k8s` 但未提供 `ADP_K8S_KUBECONFIG`/`KUBECONFIG`
- **WHEN** 平台校验运行配置
- **THEN** 非生产环境 MUST 输出明确告警，`ENV=prd` 时 MUST 拒绝启动

#### Scenario: 本地联调启用 workspace

- **GIVEN** 本地以 `WORKSPACE_ENABLED=true`、`WORKSPACE_BACKEND=local` 与 `WORKSPACE_BASEDIR` 启动平台
- **WHEN** `_agent-creator` 发起会话并调用文件或命令工具
- **THEN** 会话 MUST 获得独立工作目录，工具 MUST 可读写该目录
- **AND** 非本地环境启动校验 MUST 提示 `local` 无容器隔离、仅限本地联调

### Requirement: 文档与数据产物产出及下载

平台 MUST 使模型能够通过 workspace 工具产出文档与数据文件，并提供统一的产物清单与下载门面：`opentrek_http` 后端走 SDK 原生产物接口，`local` 与 `k8s` 后端经统一文件端口读取对应会话的 `outputs` 目录，对外返回结构 MUST 一致。

#### Scenario: 本地或 K8s 后端产物清单与下载

- **GIVEN** 会话在 `local` 或 `k8s` 后端的 `outputs` 目录下生成了文档或数据文件
- **WHEN** 调用平台 `/api/workspace/files` 或下载接口
- **THEN** 平台 MUST 列出该会话的产物文件并提供下载
- **AND** 返回结构 MUST 与 `opentrek_http` 后端路径的一致

#### Scenario: 镜像包含文档与数据分析依赖

- **GIVEN** 平台镜像已构建
- **WHEN** 在 workspace 中生成 docx/xlsx/pptx/pdf 或进行数据分析绘图
- **THEN** 镜像 MUST 预装相应基础库，无需模型运行时联网安装

### Requirement: 会话附件上传入箱

平台 MUST 支持会话附件上传并按会话送入 workspace 输入目录：本地无对象存储时由平台受管上传服务保存并调用统一文件端口写入工作区 `inputs`（本地目录或 K8s 沙箱后端）；生产配置对象存储时走 SDK 原生上传与入箱能力；会话消息 MUST 按 SDK 多模态 `content` 契约传递附件，并兼容旧纯文本消息。

#### Scenario: 本地或 K8s 附件入箱

- **GIVEN** 用户在会话中提交附件且工作区已启用
- **WHEN** 平台处理上传
- **THEN** 附件 MUST 被保存并落到对应会话工作区的 `inputs` 目录
- **AND** 模型 MUST 能通过 workspace 工具读取该附件

#### Scenario: 旧消息兼容

- **GIVEN** 客户端发送仅含纯文本 `content` 的消息
- **WHEN** 平台转发并处理消息
- **THEN** 会话 MUST 正常执行，不因缺失附件字段报错
