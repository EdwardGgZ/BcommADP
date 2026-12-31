# adapter-spi Specification

## Purpose
TBD - created by archiving change introduce-adapter-spi-and-knowledge-port. Update Purpose after archive.

## Requirements

### Requirement: 框架适配器 SPI 契约
系统 MUST 提供框架中立的 `FrameworkAdapter` 协议与端口注册表，使任意框架实现可按同一契约接入；适配器 MUST 能解析 `REQUIRED_PORTS` 中全部端口，并在注册时完成校验，不得延迟到首次请求才暴露缺失端口。

#### Scenario: 注册一个完整实现
- GIVEN 一个实现了 `FrameworkAdapter` 且能解析全部必需端口的适配器
- WHEN 调用 `register_adapter("other", adapter)`
- THEN 该适配器进入注册表并出现在 `available_adapters()` 中

#### Scenario: 拒绝不完整实现
- GIVEN 一个无法解析某必需端口的适配器
- WHEN 调用 `register_adapter("broken", adapter)`
- THEN 注册 MUST 失败并抛出明确错误，注册表不产生该条目

### Requirement: 配置驱动的单一框架选择
系统 MUST 按部署参数 `BOCOMADP_FRAMEWORK`（默认 `bocomagent`）选择唯一的框架实现；所选框架未注册时 MUST 立即失败并列出可用框架，不得静默回退到默认实现。

#### Scenario: 默认框架
- GIVEN 未设置 `BOCOMADP_FRAMEWORK`
- WHEN 调用 `get_adapter()`
- THEN 返回内建 `bocomagent` 适配器

#### Scenario: 选择未注册框架
- GIVEN `BOCOMADP_FRAMEWORK=unknown` 且 `unknown` 未注册
- WHEN 调用 `get_adapter()`
- THEN MUST 抛出 `LookupError` 并包含可用框架列表

### Requirement: 端口门面与业务层边界
系统 MUST 通过 `adapters` 门面函数解析 10 个框架端口，业务层 MUST NOT 直接 import `adapters.bocomagent` 的端口工厂；门面函数返回对应 `Protocol` 类型并保持延迟解析。

#### Scenario: 业务层经门面获取端口
- GIVEN 任一业务模块需要 `AgentConfigPort`
- WHEN 调用 `adapters.get_agent_config_policy()`
- THEN 返回当前选中框架的 `AgentConfigPort` 实现，且业务模块无 `adapters.bocomagent` 端口工厂 import

#### Scenario: 切换框架后端口随框架变化
- GIVEN 注册了另一个框架适配器并设为 `BOCOMADP_FRAMEWORK`
- WHEN 调用任一端口门面函数
- THEN 返回新框架解析的实现，业务代码无需改动
