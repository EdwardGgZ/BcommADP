# knowledge-port Specification

## Purpose
TBD - created by archiving change introduce-adapter-spi-and-knowledge-port. Update Purpose after archive.

## Requirements

### Requirement: 知识检索端口契约
系统 MUST 提供框架中立的 `KnowledgePort`，定义 `search_knowledge` 与 `search_faq` 两个异步检索方法，返回结构与现有 `SearchService` 一致（`available` / `message` / `query` / `results` / `total`），服务不可用时按既有降级语义返回不可用结果，不向上抛异常。

#### Scenario: 知识库混合检索
- GIVEN 已配置知识库检索地址
- WHEN 调用 `KnowledgePort.search_knowledge(query, user_code="u1")`
- THEN 返回 `available=true` 的检索结果且透传 `user_code`

#### Scenario: FAQ 检索
- GIVEN 已配置 FAQ 检索地址
- WHEN 调用 `KnowledgePort.search_faq(query, user_code="u1")`
- THEN 只召回 FAQ 类型结果，返回结构符合约定

#### Scenario: 服务不可用降级
- GIVEN 未配置检索地址或检索服务调用失败
- WHEN 调用任一检索方法
- THEN 返回 `available=false` 与可读提示，不抛异常

### Requirement: 自定义知识库后端分派
系统 MUST 通过 `adapters.get_knowledge_port()` 按 `capabilities` 的 `knowledge` 后端解析实现，平台自定义实现委托 `SearchService`；平台知识库路由与运行期知识检索工具 MUST 收敛到该端口，新增后端不得改动业务调用方。

#### Scenario: 平台后端解析
- GIVEN `knowledge` 能力后端为 `platform`
- WHEN 调用 `get_knowledge_port()`
- THEN 返回委托 `SearchService` 的 `KnowledgePort` 实现

#### Scenario: 路由与工具共用端口
- GIVEN 平台知识库搜索路由与 `platform_knowledge_search` 工具
- WHEN 发起知识检索
- THEN 两者均经 `KnowledgePort` 执行，返回结构保持兼容
