# 质量门禁与割接规格增量

## ADDED Requirements

### Requirement: 三层测试基线

迁移 MUST 建立框架层、服务层、企业适配层三层测试基线，并在 CI 中执行核心冒烟用例。

#### Scenario: 基线建立

- **GIVEN** 源框架存在框架测试、agent_service 服务测试与 bocomadp 适配层测试
- **WHEN** 建立迁移验收基线
- **THEN** 三层测试 MUST 可在新旧环境分别执行
- **AND** 团队工具、AG-UI 协议、deer-flow 桥接、HITL 与 SSE MUST 纳入核心用例集

#### Scenario: CI 冒烟门禁

- **GIVEN** 一次代码或配置变更提交
- **WHEN** CI 执行
- **THEN** 最小闭环用例（装配、会话、SSE、身份）MUST 全部通过
- **AND** 失败时 MUST 能定位到受影响 capability

### Requirement: 双跑与灰度

割接 MUST 在一个月（4 周）内完成，经过影子流量双跑与分批灰度，不直接全量切换；W4 为统一割接窗口。

#### Scenario: 影子流量对比

- **GIVEN** 新旧服务同时部署
- **WHEN** 同一请求分别发往两侧
- **THEN** 最终回复、工具调用序列与事件类型 MUST 一致或差异已闭环
- **AND** 差异清单 MUST 记录原因与处理结论

#### Scenario: 分批灰度

- **GIVEN** 双跑差异已闭环
- **WHEN** 按租户或用户分批放量
- **THEN** 每批 MUST 有观察期与回滚条件
- **AND** 灰度期间出现 P0/P1 故障 MUST 立即停止放量

### Requirement: 回滚能力

割接 MUST 保留旧服务与数据快照，并具备在约定 RTO 内回切的能力。

#### Scenario: 回滚演练

- **GIVEN** 新服务已灰度上线
- **WHEN** 执行回滚演练
- **THEN** 上游 MUST 可切回旧接口契约
- **AND** 新服务产生的数据 MUST 按约定策略处理，不污染旧库
- **AND** 回滚后 MUST 执行基线用例验证核心链路
- **AND** 演练耗时 MUST 满足约定 RTO

### Requirement: 变更归档

迁移完成后 MUST 通过 OpenSpec 校验并归档变更，主规格 MUST 反映迁移后的当前行为。

#### Scenario: 归档校验

- **GIVEN** `tasks.md` 中所有任务已勾选完成
- **WHEN** 执行 `openspec validate --strict` 与 `openspec archive`
- **THEN** 校验 MUST 通过
- **AND** 变更目录 MUST 移入 `openspec/changes/archive/`
- **AND** 主规格 MUST 更新为迁移后的行为
