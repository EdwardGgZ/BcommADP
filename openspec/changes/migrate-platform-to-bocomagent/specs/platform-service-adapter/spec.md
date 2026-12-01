# 平台服务契约适配规格增量

## ADDED Requirements

### Requirement: 会话与消息接口契约

上游调用方 MUST 使用目标框架的会话与消息接口，事件流 MUST 使用框架生成的 AG-UI SSE 事件。

#### Scenario: 建会话与发消息

- **GIVEN** 一个上游业务系统需要发起智能体问答
- **WHEN** 调用目标框架接口
- **THEN** MUST 使用 `/api/sessions` 创建会话
- **AND** MUST 使用 `/api/sessions/{id}/messages` 发送消息
- **AND** MUST 通过对应 `/stream` 接口订阅事件流

#### Scenario: HITL 与错误事件

- **GIVEN** 智能体执行中触发工具确认或异常
- **WHEN** 事件流推送到前端
- **THEN** 确认卡片与错误码 MUST 符合 AG-UI 事件约定
- **AND** 前端 MUST 能通过 confirm 接口续跑被暂停的任务

### Requirement: 身份统一

平台调用 MUST 以 GUWP 为唯一身份来源，旧版 `X-User-ID`、`login_name`、`user_name` 头 MUST 被替换。

#### Scenario: 合法身份请求

- **GIVEN** 请求携带合法 `guwptoken`
- **WHEN** 调用任意需要身份的会话接口
- **THEN** 服务 MUST 解析出用户身份并绑定会话
- **AND** `/auth/me` MUST 返回一致身份信息

#### Scenario: 无身份请求

- **GIVEN** 请求未携带任何身份凭证
- **WHEN** 调用需要身份的会话接口
- **THEN** 路由层 MUST 返回 401
- **AND** 不得回退到 `X-User-ID` 等旧头

### Requirement: 本地存储资源优先接入

初期数据库与存储资源服务 MUST 在本地部署接入：MySQL 8.4.6 容器、Redis standalone 与 Mock 服务；生产切换 MUST 仅通过环境变量完成，不改业务代码。

#### Scenario: 本地数据库与缓存启动

- **GIVEN** 本地无行内 OceanBase 与 Redis 服务
- **WHEN** 执行一键启动脚本
- **THEN** MySQL 8.4.6 容器 MUST 提供 `bocomagent` 库与 utf8mb4 字符集
- **AND** MUST NOT 使用 MySQL 8.4 已移除的 `mysql_native_password` 参数
- **AND** Redis MUST 以 standalone 模式在 127.0.0.1:6379 可达

#### Scenario: 建表与表所有权

- **GIVEN** 本地数据库为空库
- **WHEN** 服务启动
- **THEN** `init_db` MUST 创建 `sessions`、`messages`、`webhook_config` 与记忆表
- **AND** 6 张管理态表 MUST 仅由框架在 `database` 模式下创建和写入
- **AND** 工程 MUST NOT 手工修改任何运行态或管理态表结构

#### Scenario: 本地 Mock 与外部服务

- **GIVEN** 行内 ELLM/GUWP/技能市场/FAQ/记忆服务不可达
- **WHEN** 执行 `mock/start.sh --all`
- **THEN** ELLM(9200)、GUWP(9300)、skillhub(9090)、jiaoxin-mcp(8080)、FAQ(9400)、memory(9401) MUST 全部启动
- **AND** OSS 配置留空时上传 MUST 走本地目录降级

#### Scenario: 存量会话迁移

- **GIVEN** 旧平台中存在历史会话与消息
- **WHEN** 执行迁移脚本
- **THEN** 会话与消息 MUST 可在新服务中查询
- **AND** 迁移脚本 MUST 输出条数与抽取校验结果

#### Scenario: 用户隔离

- **GIVEN** 两个不同用户各有会话
- **WHEN** 任一用户请求读取对方会话
- **THEN** 服务 MUST 拒绝访问
- **AND** 工作区中的文件与工具执行结果 MUST 按用户隔离

#### Scenario: 生产切换

- **GIVEN** 本地验证已完成
- **WHEN** 切换到 sit/uat/prd 环境
- **THEN** 仅 `.env.{sit,uat,prd}` 中的数据库/Redis/GUWP/ELLM/OSS 地址与凭据发生变化
- **AND** 业务代码与配置结构 MUST 保持不变

### Requirement: 可观测与开关治理

迁移后的服务 MUST 保持 trace_id 日志贯通与指标采集，工作区开关与配置生效方式 MUST 可审计。

#### Scenario: 链路追踪

- **GIVEN** 一次完整问答包含模型调用与工具调用
- **WHEN** 查询日志与指标
- **THEN** 模型与工具 span MUST 串联在同一 trace_id 下
- **AND** token 消耗与预算告警指标 MUST 可采集

#### Scenario: 发布窗口区分

- **GIVEN** 一次变更同时包含热更配置与重启生效配置
- **WHEN** 执行灰度发布
- **THEN** 发布流程 MUST 将两类配置拆分为不同窗口
- **AND** 每个窗口 MUST 有对应验收检查项
