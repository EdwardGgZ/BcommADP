# 质量门禁与割接规格增量

## ADDED Requirements

### Requirement: 分层测试基线

迁移 MUST 建立平台集成单测与端到端验收两层测试基线，并把可重复执行的最小闭环纳入 CI。

#### Scenario: 单测基线建立

- **GIVEN** 平台已实现标识映射、manage 客户端、Agent 服务、Skill/Tool 绑定、配置挂载、迁移与编排映射
- **WHEN** 执行单元测试
- **THEN** 21 个核心单测 MUST 全部通过
- **AND** 每个 capability MUST 有对应测试路径，失败时可定位到受影响模块

#### Scenario: CI 冒烟门禁

- **GIVEN** 一次代码或配置变更提交
- **WHEN** CI 执行
- **THEN** 单测与 `docker compose config` MUST 全部通过
- **AND** 失败时 MUST 能定位到受影响 capability

### Requirement: 容器制品验收

割接前 MUST 用真实 SDK whl 完成容器首次启动验收，不得以 mock 依赖替代。

#### Scenario: 真实 whl 安装与启动

- **GIVEN** 最新 `bocomagent-*.whl` 及其依赖 whl 已放入 `wheels/` 或已配置 `BOCOM_WHEEL_INDEX`
- **WHEN** 执行 `docker compose up -d --build`
- **THEN** 平台镜像 MUST 成功安装最新 SDK 依赖
- **AND** `/api/manage/health` MUST 返回可用
- **AND** MySQL、Redis、platform、console 四个服务 MUST 全部 healthy

#### Scenario: 制品缺失门禁

- **GIVEN** 本地无 whl 且未配置私有源
- **WHEN** 准备执行容器验收
- **THEN** 验收 MUST 判定为阻塞
- **AND** MUST NOT 以跳过依赖安装的方式宣称通过

### Requirement: 同输入回放验收

进入割接前 MUST 完成核心场景同输入回放，回复、工具调用序列、事件序列与权限行为对齐。

#### Scenario: 回放对齐

- **GIVEN** 存量核心场景的输入与预期事件序列
- **WHEN** 分别在新旧服务执行
- **THEN** 最终回复、工具调用序列与事件类型 MUST 一致或差异已闭环
- **AND** 差异清单 MUST 记录原因与处理结论

#### Scenario: 回放门禁

- **GIVEN** 回放存在差异未闭环
- **WHEN** 准备进入割接
- **THEN** 割接 MUST 被阻止

### Requirement: 双跑与灰度

割接 MUST 经过影子流量双跑与分批灰度，不直接全量切换；任务按条目推进，不做时间承诺。

#### Scenario: 影子流量对比

- **GIVEN** 新旧服务同时部署
- **WHEN** 同一请求分别发往两侧
- **THEN** 最终回复与事件序列 MUST 一致或差异已闭环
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
- **AND** SDK 配置 MUST 可切回 `CONFIG_SOURCE=file` 或旧配置基线
- **AND** 新服务产生的数据 MUST 按约定策略处理，不污染旧库
- **AND** 回滚后 MUST 执行最小闭环用例验证核心链路
- **AND** 演练耗时 MUST 满足约定 RTO

### Requirement: 变更归档

迁移完成后 MUST 通过 OpenSpec 校验并归档变更，主规格 MUST 反映迁移后的当前行为。

#### Scenario: 归档校验

- **GIVEN** `tasks.md` 中所有任务已勾选完成
- **WHEN** 执行 `openspec validate --strict` 与 `openspec archive`
- **THEN** 校验 MUST 通过
- **AND** 变更目录 MUST 移入 `openspec/changes/archive/`
- **AND** 主规格 MUST 更新为迁移后的行为

### Requirement: 覆盖完整性门禁

归档前 MUST 核验能力覆盖三档的落地状态，确保保留项有任务、放弃项有登记、SDK 已有项未被重复实现。

#### Scenario: 三档覆盖核验

- **GIVEN** `design.md` D12–D16 的 A/B/C 档能力与取舍结论
- **WHEN** 执行归档前检查
- **THEN** 每个 C 档保留项 MUST 在 `tasks.md` 有对应已完成条目
- **AND** 每个 C 档放弃项 MUST 在 Non-Goals 中登记且无隐含实现
- **AND** A 档能力 MUST NOT 在 `src/bocomadp/` 出现等价的第二套实现

#### Scenario: 工程化资产门禁

- **GIVEN** 前端 `lint`/`build`、basedpyright、四服务 healthcheck 与模型连通性脚本可用
- **WHEN** CI 或手工门禁执行
- **THEN** lint、类型检查、前端构建与健康检查 MUST 纳入 CI
- **AND** 模型连通性脚本 MUST 作为手工门禁，失败时输出非零退出码
- **AND** OTel trace 与 BizLogger MUST 可凭 trace_id 拉取完整链路

#### Scenario: 范围外登记

- **GIVEN** TTS、IM 渠道 Channel、图片理解/OCR、真实微应用通道联调、用户级记忆灰度、debate、原 A2A 协议
- **WHEN** 规划或验收涉及这些能力
- **THEN** MUST 引用 `design.md` D16 的放弃结论
- **AND** MUST NOT 在未新增变更的情况下为其创建任务

#### Scenario: 场景接入验收

- **GIVEN** 深度研究前端以固定 `agent_code` 接入，业务数据来自平台接口而非 `src/data.js`
- **WHEN** 执行场景端到端验收
- **THEN** 建任务、事件流映射、确认计划、取消/重试、知识库引用与监控看板 MUST 可用
- **AND** AG-UI 与场景事件的映射表 MUST 可复核，`Last-Event-ID` 重放 MUST 有效

#### Scenario: 场景隔离验收

- **GIVEN** 框架层 `src/bocomadp/scenarios/` 与至少一个场景实现
- **WHEN** 新增第二个最小场景
- **THEN** 新场景 MUST 只新增场景目录或独立包，MUST NOT 修改框架层、`routers/` 或 `services/`
- **AND** 框架层代码搜索 MUST NOT 命中具体场景的路径、事件名或状态字段

#### Scenario: 看齐依据核验

- **GIVEN** 任务 50–55 标为看齐原平台，任务 57 标为场景新增
- **WHEN** 执行归档前检查
- **THEN** 看齐项 MUST 有原平台后端证据，新增项 MUST 有自建或放弃决策
- **AND** 前端演示数据 MUST NOT 作为后端能力证据

#### Scenario: 外部引擎边界核验

- **GIVEN** deer-flow 作为外部研究引擎或算法参考
- **WHEN** 执行归档前检查
- **THEN** 默认 compose MUST NOT 包含该引擎或其 PostgreSQL/MinIO/Nginx 依赖
- **AND** AG-UI 与 GUWP 身份口径 MUST NOT 被外部引擎协议覆盖

#### Scenario: 网关插件演进核验

- **GIVEN** 任务 69–72 的 A/B/C 分档演进
- **WHEN** 执行归档前检查
- **THEN** A 档能力 MUST NOT 仍由场景后端透传
- **AND** B 档缺口 MUST 由平台统一提供且可复用
- **AND** C 档场景语义 MUST 以插件形式保留，前端场景语义 MUST NOT 退化为浏览器内存状态

#### Scenario: 版本管理核验

- **GIVEN** 任务 73–76、80–83 的版本与配置组织能力
- **WHEN** 执行归档前检查
- **THEN** 创建与每次配置更新 MUST 生成 `vYYYYMMDD.N` 版本与完整快照；未绑定 ELLM 场景码时归公开作用域并照常生成
- **AND** 一个场景码 MUST 能列出其下多个 `agent_code` 的版本，每个 agent 各自标注当前版本且独立切换，切换一个 agent MUST NOT 影响同场景其他 agent
- **AND** 存量单列主键的 `platform_scene_binding` MUST 能幂等升级为 `(scene_code, agent_code)` 复合主键而不丢已有绑定
- **AND** 多场景 MUST 在单套配置中无同名冲突，无版本后缀冗余 Agent
- **AND** 平台对外身份 MUST 为 `agent_code`，SDK 32 位标识 `sdk_agent_id` MUST 仅落身份表且不暴露为业务键
- **AND** 身份/绑定/版本三表 MUST 在同一 MySQL 事务提交，生产后端为 `BOCOMADP_STORAGE_BACKEND=mysql`
