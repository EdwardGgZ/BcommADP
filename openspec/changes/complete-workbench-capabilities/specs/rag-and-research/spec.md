# 检索与深度研究规格增量

## ADDED Requirements

### Requirement: 统一知识检索

平台 MUST 提供统一 `SearchService` 封装 FAQ 检索与知识库检索，平台知识检索路由与运行期工具 `platform_knowledge_search` MUST 复用该服务；检索结果 MUST 返回命中片段与来源信息。

#### Scenario: 智能体知识检索

- **GIVEN** 知识服务已配置可用
- **WHEN** `_agent-creator` 调用 `platform_knowledge_search` 查询知识库
- **THEN** 工具 MUST 返回命中的知识片段与来源（如文档/问答标识）
- **AND** 返回结构 MUST 使用平台内部 snake_case 契约

#### Scenario: 知识服务未配置

- **GIVEN** 知识服务未配置或不可达
- **WHEN** 执行知识检索
- **THEN** 响应 MUST 给出明确不可用提示，不得抛出未处理异常

### Requirement: 联网检索工具

平台 MUST 提供运行期工具 `platform_online_search`，通过环境变量（如 `ONLINE_SEARCH_API_BASE_URL`）对接外部搜索服务；未配置时 MUST 返回明确的不可用提示。

#### Scenario: 联网检索可用

- **GIVEN** 已配置外部搜索服务地址
- **WHEN** 智能体调用 `platform_online_search`
- **THEN** 工具 MUST 返回检索结果（标题、链接、摘要）并绑定给 `_agent-creator`

#### Scenario: 联网检索未配置

- **GIVEN** 未配置外部搜索服务
- **WHEN** 智能体调用 `platform_online_search`
- **THEN** 工具 MUST 返回明确不可用提示，不影响其他工具执行

### Requirement: 深度研究工作台闭环

平台 MUST 通过 `_agent-creator` 内置系统提示词中的深度研究方法规范，结合知识检索、联网检索与 workspace 工具在工作台内完成资料检索与研究报告产出，报告 MUST 落到 workspace `outputs` 目录并可下载；不得伪造无来源的 `deep-research` 内置技能文件。

#### Scenario: 工作台深度研究产出报告

- **GIVEN** workspace 与检索工具已启用，`_agent-creator` 已注入研究方法提示与检索工具
- **WHEN** 用户在工作台发起深度研究需求
- **THEN** 智能体 MUST 能调用检索工具收集资料并在 workspace 生成研究报告文件
- **AND** 报告文件 MUST 出现在该会话产物清单中且可下载

#### Scenario: 外部深度研究前端对接边界

- **GIVEN** 外部深度研究前端需要注入研究配置
- **WHEN** 评估接入方式
- **THEN** MUST 通过平台自定义中间件通道（`MIDDLEWARE_ENABLED`、`MIDDLEWARE_MODULES`、`middlewares.yml`）作为独立对接项处理
- **AND** MUST NOT 修改 SDK 消息契约或 whl 源码
