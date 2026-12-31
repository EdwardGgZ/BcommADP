# 设计：框架适配器 SPI 与自定义知识库端口

## 技术决策

### D1 端口协议与 SPI 契约分离
`sdk/ports.py` 保持为「平台访问框架能力的端口协议」真源，只增加 `KnowledgePort`。
框架适配器 SPI 契约与注册表放在 `adapters/spi.py`，属于适配层装配机制，不污染端口协议。

`FrameworkAdapter` 用 `@runtime_checkable Protocol` 定义最小契约：
- `name: str`：框架标识；
- `resolve(port_type: type[T]) -> T`：按端口协议类型解析实现；
- `register_session_auth_provider() -> None`：请求级认证参数注入钩子（无需求的框架可空实现）。

`REQUIRED_PORTS` 明确列出 10 个必需端口，`register_adapter` 在注册时即校验适配器
能解析全部必需端口，避免「半实现框架」在首次请求时才暴露。

### D2 配置驱动的单一框架选择
`adapters/spi.py` 维护 `dict[str, FrameworkAdapter]` 注册表，按
`BOCOMADP_FRAMEWORK`（默认 `bocomagent`）选择唯一实现。`get_adapter()` 校验所选
框架已注册，未注册时抛 `LookupError` 并列出可用框架，做到启动期/首次使用即失败，
不做静默回退。注册表提供 `register_adapter` 供新框架接入，测试可用 `reset_adapters`
恢复内建状态。

### D3 bocomagent 作为内建实现，复用现有工厂
`adapters/bocomagent/adapter.py` 的 `BocomAgentAdapter` 复用 `bocomagent/__init__.py`
现有 10 个 `@lru_cache` 工厂函数建立 `port_type -> factory` 映射，不重写实现、不引入
SDK 提前 import（工厂本身延迟 import SDK，保持无 SDK 环境可导入）。
`adapters/__init__.py` 在导入时注册该内建适配器，业务层无需显式装配。

### D4 端口门面与延迟解析
`adapters/__init__.py` 导出 10 个 `get_*()` 门面函数，统一调用
`get_adapter().resolve(PortType)`。这使业务层从绑定具体子包
`adapters.bocomagent` 变为依赖 SPI 门面；`get_*` 仍返回对应 `Protocol` 类型，
调用方零感知。门面函数保持延迟解析，不在模块导入期触发框架选择。

### D5 自定义知识库端口与后端分派
`KnowledgePort` 定义 `search_knowledge(query, *, user_code="")` 与
`search_faq(query, *, user_code="")`，返回结构与 `SearchService` 一致
（`available/message/query/results/total`），保持调用方契约不变。

`PlatformKnowledgePort` 委托 `SearchService` 走行内 `REQ_MESSAGE` 检索，
构造可注入 `SearchService` 便于测试；`adapters.get_knowledge_port()` 按
`capabilities.get_backend("knowledge")` 解析后端，当前仅 `platform` 一种，
新增后端只需在分派表登记实现，业务代码不动。

`products/knowledge.py` 的 `/{kb_id}/search` 与 `products/agent_tools.py` 的
`platform_knowledge_search` 均收敛到 `get_knowledge_port()`；`search_online`
属联网检索，不在 `KnowledgePort` 范围内，保持原路径。

### D6 边界约束收紧
`tests/test_sdk_boundary.py` 增加断言：业务层（`src/bocomadp`，排除 `adapters/`）
不得从 `bocomagent` 端口工厂子包直接 import 门面函数（`get_*` /
`register_session_auth_provider`），必须经 `adapters` 门面。
对 `adapters.bocomagent.{concurrency,workspace,session_slot}` 具体子模块的引用本轮
豁免，待后续单独收敛，测试明确标注该豁免范围。

## 风险与后续

- 第二个框架接入时，除实现 `FrameworkAdapter` 外仍需处理并发/工作区/槽位子模块，
  本轮SPI 只覆盖 10 个端口 + `KnowledgePort`；后续按同一模式逐块抽象。
- `get_adapter()` 每次解析读取环境变量，成本可忽略；多副本下框架由部署参数统一决定，
  不做运行期热切换。
- `KnowledgePort` 目前只有 `platform` 实现，SDK 原生 `config.knowledge` 仍由 SDK
  `build_knowledge_tools` 装配，两者职责不同，不在本轮合并。
