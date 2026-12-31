# 变更提案：引入框架适配器 SPI 与自定义知识库端口

## 为什么

平台当前只有 `src/bocomadp/adapters/bocomagent` 一个框架实现。虽然 `sdk/ports.py`
已定义 10 个框架中立端口，且 `tests/test_sdk_boundary.py` 禁止业务层直接 import
`bocomagent`，但适配层自身缺少 SPI 契约与框架注册/选择机制：`adapters/__init__.py`
只有一句说明，业务层则直接 `from ..adapters.bocomagent import get_*` 绑定具体框架子包。

知识库方面，`products/knowledge.py` 与 `services/search_service.py` 各自直接实例化
`SearchService`，检索后端没有可替换的协议边界，无法在保持业务代码不变的前提下接入
自定义知识库实现或替换检索后端。

## 做什么

1. **框架适配器 SPI**：在 `adapters` 层定义框架中立的 `FrameworkAdapter` 协议与
   `register_adapter` / `get_adapter` / `available_adapters` 注册表；按配置
   `BOCOMADP_FRAMEWORK`（默认 `bocomagent`）选择唯一框架实现，未注册框架启动即失败。
   `bocomagent` 作为首个内建实现注册。
2. **端口门面收敛**：`adapters/__init__.py` 提供 10 个端口的统一门面函数，全部经
   `get_adapter().resolve(PortType)` 分发；业务层对这些端口的调用改为 import 门面，
   不再直接绑定 `adapters.bocomagent`。并发/工作区/槽位子模块的具体依赖本轮不动。
3. **自定义知识库端口**：在 `sdk/ports.py` 新增 `KnowledgePort`（`search_knowledge` /
   `search_faq`），实现 `PlatformKnowledgePort` 委托现有 `SearchService`，经
   `adapters.get_knowledge_port()` 按 `capabilities` 的 `knowledge` 后端解析。
   `products/knowledge.py` 与 `products/agent_tools.py` 的知识检索收敛到该端口。
4. **边界与回归测试**：扩展 `tests/test_sdk_boundary.py` 禁止业务层直接 import
   `adapters.bocomagent` 的端口工厂；新增 SPI 注册表、门面分发与知识库端口回归测试。

## 影响面

- `src/bocomadp/sdk/ports.py`：新增 `KnowledgePort`
- `src/bocomadp/adapters/spi.py`（新增）：SPI 契约、注册表、端口集合校验
- `src/bocomadp/adapters/bocomagent/adapter.py`（新增）：`BocomAgentAdapter` 实现
- `src/bocomadp/adapters/knowledge.py`（新增）：`PlatformKnowledgePort` 实现
- `src/bocomadp/adapters/__init__.py`：端口门面与知识库端口门面
- 业务层 10 个端口工厂 import 收敛（`bootstrap.py`、`products/*`、`services/*`、`runtime/middlewares/*`）
- `src/bocomadp/products/knowledge.py`、`products/agent_tools.py`：检索走 `KnowledgePort`
- `tests/test_sdk_boundary.py`、`tests/test_bocomadp_adapter_spi.py`（新增）

## 范围外

- 不接入第二个真实框架实现，仅验证 SPI 可扩展性与 `bocomagent` 内建实现。
- 不抽象并发/工作区/槽位/启动时序（`adapters.bocomagent.*` 子模块），保持本轮改动可控。
- 不改 SDK 1.3.5 whl、不改框架运行态与表结构、不引入新的知识库存储。
- 不做 L2/L3 智能体分层或跨框架联动。
