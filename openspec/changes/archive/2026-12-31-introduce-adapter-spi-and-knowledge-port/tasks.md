# 实施清单：框架适配器 SPI 与自定义知识库端口

## 契约
- [x] 1. `sdk/ports.py` 新增 `KnowledgePort`（`search_knowledge` / `search_faq`）
- [x] 2. `adapters/spi.py` 定义 `FrameworkAdapter` 协议、`REQUIRED_PORTS` 与注册表
      （`register_adapter` / `get_adapter` / `available_adapters` / `reset_adapters`）
- [x] 3. `adapters/bocomagent/adapter.py` 实现 `BocomAgentAdapter` 并注册内建实现

## 能力
- [x] 4. `adapters/knowledge.py` 实现 `PlatformKnowledgePort`（委托 `SearchService`）
- [x] 5. `adapters/__init__.py` 提供 10 个端口门面与 `get_knowledge_port()` 分派

## 收敛
- [x] 6. 业务层 10 个端口工厂 import 收敛到 `adapters` 门面
- [x] 7. `products/knowledge.py` 与 `products/agent_tools.py` 知识检索收敛到 `KnowledgePort`

## 验证
- [x] 8. 扩展 `tests/test_sdk_boundary.py` 并新增 `tests/test_bocomadp_adapter_spi.py`
- [x] 9. 全量单测通过；`openspec validate introduce-adapter-spi-and-knowledge-port --strict` 通过并归档
