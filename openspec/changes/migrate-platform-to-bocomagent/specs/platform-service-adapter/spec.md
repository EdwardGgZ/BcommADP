# 平台服务契约适配规格增量

## ADDED Requirements

### Requirement: 会话与消息接口契约

上游调用方 MUST 使用 SDK 的会话与消息接口，事件流 MUST 使用 SDK 生成的 AG-UI SSE 事件。

#### Scenario: 建会话与发消息

- **GIVEN** 一个上游业务系统需要发起智能体问答
- **WHEN** 调用平台 API
- **THEN** MUST 使用 `/api/sessions` 创建会话
- **AND** MUST 使用 `/api/sessions/{id}/messages` 发送消息
- **AND** MUST 通过对应 `/stream` 接口订阅事件流

#### Scenario: HITL 与错误事件

- **GIVEN** 智能体执行中触发工具确认或异常
- **WHEN** 事件流推送到前端
- **THEN** 确认卡片与错误码 MUST 符合 AG-UI 事件约定
- **AND** 前端 MUST 能通过 confirm 接口续跑被暂停的任务
- **AND** AG-UI MUST 作为平台内部标准协议，本期 MUST NOT 开放场景自定义事件

### Requirement: 智能体标识映射

平台对外 MUST 统一使用 `agent_code`，与 SDK `agent_code` 同名同义且创建后不可变；SDK 自生成的 32 位标识 MUST 以 `sdk_agent_id` 单独持久化，仅用于导入导出身份判定，MUST NOT 作为平台对外身份。平台 MUST NOT 再提供 `agent_id` 兼容别名。

#### Scenario: 标识转换

- **GIVEN** 管理端或场景前端传入平台 `agent_code`
- **WHEN** 调用 SDK manage API 或会话接口
- **THEN** 适配层 MUST 原样透传为 SDK `agent_code`
- **AND** 返回给调用方的字段 MUST 使用 `agent_code`

#### Scenario: 标识生成

- **GIVEN** 调用方创建或复制智能体且未显式指定 `agent_code`
- **WHEN** 平台受理请求
- **THEN** 平台 MUST 按 `<scene_code>_<slug(name)>` 生成 `agent_code`
- **AND** 名称为中文等无 ASCII 段时 MUST 退回 `<scene_code>_<随机后缀>`，保证编码合法可读
- **AND** 未绑定场景的智能体 MUST 使用 `unscoped` 前缀
- **AND** 前端 MUST NOT 生成 `agent_code`，标识生成 MUST 只发生在平台侧
- **AND** 生成值冲突（SDK 409）时 MUST 重新生成并重试，MUST NOT 直接失败

#### Scenario: 显式标识校验

- **GIVEN** 调用方创建或复制智能体时显式传入 `agent_code`
- **WHEN** 平台受理请求
- **THEN** 平台 MUST 先按标识契约校验格式，非法时返回 400
- **AND** 该值 MUST 原样使用，MUST NOT 被改写或重新生成
- **AND** 标识已被占用时创建/复制 MUST 返回 409，并在响应中带出冲突标识
- **AND** 平台 MUST 提供 `GET /platform/agents/availability?agent_code=` 供前端预检，返回格式校验结果与是否已被占用

#### Scenario: SDK 内部标识隔离

- **GIVEN** SDK 创建响应含 32 位 `agent_code`
- **WHEN** 平台登记场景智能体
- **THEN** 该值 MUST 写入 `platform_agent_identity.sdk_agent_id`
- **AND** 平台 MUST NOT 将其作为 `agent_code` 或返回给调用方作为业务主键

#### Scenario: 旧标识不保留

- **GIVEN** 存量平台使用服务端 UUID 作为 Agent 主键
- **WHEN** 执行迁移
- **THEN** 旧 UUID MUST NOT 保留，MUST 按平台 `agent_code` 重建关联

### Requirement: 身份与鉴权分层

业务 API MUST 以 GUWP 为唯一身份来源；管理端 API MUST 走独立管理鉴权，不经 GUWP。

#### Scenario: 业务 API 合法身份请求

- **GIVEN** 请求携带合法 `guwptoken`
- **WHEN** 调用任意需要身份的业务接口
- **THEN** 服务 MUST 解析出用户身份并绑定会话
- **AND** `/auth/me` MUST 返回一致身份信息

#### Scenario: 业务 API 无身份请求

- **GIVEN** 请求未携带任何身份凭证
- **WHEN** 调用需要身份的业务接口
- **THEN** 路由层 MUST 返回 401
- **AND** MUST NOT 回退到 `X-User-ID`、`login_name`、`user_name` 等旧头
- **AND** 微应用 SDK 缺失时 HTTP 直连 MUST 可作为预期降级

#### Scenario: 管理端独立鉴权

- **GIVEN** 管理端请求访问 `/api/manage/*` 或平台管理路由
- **WHEN** 请求经内网网关进入
- **THEN** 网关 MUST 校验独立运营账号 token（对应 `X-Admin-Token`）
- **AND** 无 token 或无效 token MUST 被拒绝
- **AND** 管理端 MUST NOT 依赖 GUWP 登录态

#### Scenario: 开放访问语义兼容

- **GIVEN** 本期不按用户/场景做 `agent_code` 可见性白名单
- **WHEN** 已通过身份校验的用户访问不同 Agent
- **THEN** 平台 MUST 保留原平台开放访问语义
- **AND** GUWP 身份 MUST 仅用于审计与用量统计

### Requirement: 本地存储资源与一键部署

初期运行形态 MUST 为 `docker compose` 一键启动的 MySQL、Redis、platform、console 四个服务；生产切换 MUST 仅通过环境变量完成，不改业务代码。

#### Scenario: 一键启动

- **GIVEN** 本地无行内数据库、缓存与对象存储
- **WHEN** 执行 `docker compose up -d --build`
- **THEN** MySQL 8.4.6、Redis 7.4、platform、console 四个服务 MUST 全部 healthy
- **AND** MySQL MUST 提供 `bocomagent` 库与 utf8mb4 字符集
- **AND** MUST NOT 使用 MySQL 8.4 已移除的 `mysql_native_password` 参数
- **AND** `docker compose config` MUST 通过校验

#### Scenario: 建表与表所有权

- **GIVEN** 本地数据库为空库
- **WHEN** 服务启动
- **THEN** SDK MUST 创建运行态表与 19 张配置表
- **AND** 6 张管理态表 MUST 仅由框架在 `database` 模式下创建和写入
- **AND** 平台管理 API MUST NOT 改写任何运行态或管理态表结构

#### Scenario: 本地 Mock 与外部服务

- **GIVEN** 行内 ELLM/GUWP/技能市场/FAQ/记忆服务不可达
- **WHEN** 在本地联调
- **THEN** 平台 MUST 支持通过 Mock 服务或本地降级链路完成验证
- **AND** OSS 配置留空时上传 MUST 走本地目录降级
- **AND** compose 服务集合 MUST NOT 依赖原 `mock/start.sh --all` 六服务作为启动前提

#### Scenario: 生产切换

- **GIVEN** 本地验证已完成
- **WHEN** 切换到 sit/uat/prd 环境
- **THEN** 仅 `.env.{sit,uat,prd}` 与 compose 环境变量中的数据库/Redis/GUWP/ELLM/OSS 地址与凭据发生变化
- **AND** 业务代码与配置结构 MUST 保持不变
- **AND** 行内基础设施切换清单 MUST 经平台方确认后方可执行

### Requirement: 控制台前端接入

平台 MUST 提供可操作的控制台前端，并通过同源 `/api` 代理访问平台服务。

#### Scenario: 控制台容器

- **GIVEN** `web/` 中已恢复原架构通用控制台
- **WHEN** compose 启动
- **THEN** console 服务 MUST 在 `http://localhost:3000` 可访问
- **AND** nginx MUST 将 `/api/` 代理到 `platform:8012`

#### Scenario: SSE 长连接代理

- **GIVEN** 前端订阅 `/api/sessions/{id}/stream`
- **WHEN** nginx 转发请求
- **THEN** MUST 关闭 proxy buffering 并设置长连接超时
- **AND** 事件流 MUST 不被网关缓冲或提前截断

### Requirement: 可观测与开关治理

迁移后的服务 MUST 保持 trace_id 日志贯通与指标采集，并按 `agent_code` + `scenario_id` 维度统计用量。

#### Scenario: 链路追踪

- **GIVEN** 一次完整问答包含模型调用与工具调用
- **WHEN** 查询日志与指标
- **THEN** 模型与工具 span MUST 串联在同一 trace_id 下
- **AND** token 预算 MUST 按 `agent_code` 统计，`scenario_id` MUST 作为标签维度

#### Scenario: 发布窗口区分

- **GIVEN** 一次变更同时包含热更配置与重启生效配置
- **WHEN** 执行灰度发布
- **THEN** 发布流程 MUST 将两类配置拆分为不同窗口
- **AND** 每个窗口 MUST 有对应验收检查项

### Requirement: 跨实例调用契约

平台 MUST 复用 SDK 的跨实例 REST/MCP 调用与暴露白名单，不重建原平台自研 A2A 协议。

#### Scenario: 暴露白名单

- **GIVEN** `remote_expose.yml` 的 `exposed_agents` 为空或未配置
- **WHEN** 调用方请求 `/agents/discovery` 或 `/agents/invoke`
- **THEN** 该 Agent MUST 对外不可见且不可调用
- **AND** 名单内 Agent MUST 按发现即授权语义开放

#### Scenario: HITL 旁路授权

- **GIVEN** 某 Agent 的 `allow_hitl_bypass: true`，调用方声明跳过 HITL
- **WHEN** 执行跨实例调用
- **THEN** 绕过确认 MUST 同时满足服务方授权与调用方声明
- **AND** 任一条件不满足时 MUST 返回 `requires_confirmation`

### Requirement: 平台治理能力保留

原平台具备而 SDK 缺失的调度、凭证、用量与审计能力 MUST 由平台侧自建，不得因 SDK 未提供而消失。

#### Scenario: 定时调度

- **GIVEN** 原平台存在 schedule 定时任务
- **WHEN** 迁移到 SDK 基线
- **THEN** 平台 MUST 提供业务侧表、管理端 CRUD 与执行器
- **AND** MUST 与 SDK webhook 事件回调区分

#### Scenario: 凭证管理

- **GIVEN** SDK `credential_model_router` 已实现但未挂载
- **WHEN** 平台需要凭证管理
- **THEN** 平台 MUST 评估挂载可行性，不可行时 MUST 自建
- **AND** 密钥 MUST NOT 明文出现在响应或日志

#### Scenario: token 预算与用量

- **GIVEN** 一次问答产生 token 消耗
- **WHEN** 查询用量
- **THEN** MUST 按 `agent_code` 统计并按 `scenario_id` 打标签
- **AND** 超出预算时 MUST 触发告警或护栏

#### Scenario: 统一审计查询

- **GIVEN** manage 操作人列与 HITL 审计表已有数据
- **WHEN** 审计人员查询
- **THEN** 平台 MUST 提供按时间、操作人、Agent 检索的统一接口
- **AND** 审计记录 MUST 可关联 trace_id

### Requirement: mock 按需接入

本地 mock 服务 MUST 通过独立 compose profile 按需启用，不得成为默认四服务的启动前提。

#### Scenario: profile 隔离

- **GIVEN** 执行默认 `docker compose up -d --build`
- **WHEN** 服务启动完成
- **THEN** 默认仅 MySQL、Redis、platform、console 四个服务就绪
- **AND** mock 服务 MUST NOT 因默认启动而拉起

#### Scenario: FAQ 与 ELLM 闭环

- **GIVEN** 执行 `cd deploy/mock && ./start.sh --all`（或按需指定 `MOCKS`）
- **WHEN** 平台本地进程访问 FAQ 或 ELLM
- **THEN** mock 服务 MUST 在本机端口可访问并可独立启停
- **AND** 平台配置 MUST 使用 `127.0.0.1`（本地进程）或宿主机可达地址（平台在容器中时）指向 mock 端口

#### Scenario: 可选 mock

- **GIVEN** 身份链路或 SkillHub/MCP/记忆场景需要 mock
- **WHEN** 启用对应服务
- **THEN** GUWP 9300、SkillHub 9090、JiaoXin MCP 8080、Memory 9401 MUST 可独立启用
- **AND** OSS MUST 按空配置走本地目录降级

### Requirement: 场景前端接入

场景前端 MUST 通过平台适配层接入，Agent 配置 MUST 固定在 SDK 配置真源，场景业务配置 MUST 由场景后端持有；前端 MUST NOT 直接改动 Agent 配置或用演示数据冒充后端能力。场景适配器 MUST 以 `scene_code` 注册到通用框架，具体路径、事件与状态由场景实现提供。

#### Scenario: 固定 Agent 标识

- **GIVEN** 深度研究等场景前端需要调用智能体
- **WHEN** 发起会话或任务
- **THEN** 前端 MUST 使用平台固定的 `agent_code`
- **AND** 平台 MUST 映射为 SDK `agent_code`，Agent 的 systemPrompt/skills/tools/memory MUST 保持由 SDK 配置真源管理

#### Scenario: 事件协议映射

- **GIVEN** SDK 产出 AG-UI 事件，场景前端约定 `plan`/`step`/`section`/`progress`/`done`/`error`/`ping` 事件
- **WHEN** 事件流推送到场景前端
- **THEN** 平台适配层 MUST 完成两类事件的语义映射
- **AND** MUST 保留 `id:` 与 `Last-Event-ID` 重放能力
- **AND** MUST NOT 把场景自定义事件作为平台内部协议

#### Scenario: 任务状态机封装

- **GIVEN** 场景前端需要「建任务 → 确认计划 → 执行 → 追问 → 取消/重试」
- **WHEN** 调用 `/api/v1/research/tasks/*`
- **THEN** 平台 MUST 基于 SDK `/api/sessions` 与 `/messages` 封装状态机
- **AND** 状态与前端契约 MUST 一致，失败与取消 MUST 可回放

#### Scenario: 身份与响应字段映射

- **GIVEN** 场景前端约定 `Bearer <token>`/Cookie 与 `{code,message,data}` 响应
- **WHEN** 调用业务 API
- **THEN** 平台 MUST 以 GUWP 为唯一身份源并把 `/auth/me` 字段映射为前端所需结构
- **AND** 无凭证请求 MUST 返回 401，MUST NOT 回退旧身份头

### Requirement: 网关与场景插件演进

平台能力 MUST 按 A/B/C 三档归属：平台已有的通用能力由统一网关暴露，通用缺口由平台统一建设，场景特有语义由可注册插件保留；场景后端 MUST NOT 长期代理平台已有能力。

#### Scenario: A 档能力归平台

- **GIVEN** 会话创建/查询、消息、SSE 与重放、取消、HITL、身份、上传/查看、产物下载
- **WHEN** 场景需要这些能力
- **THEN** 场景 MUST 直接调用平台统一网关，MUST NOT 在场景后端重复透传
- **AND** 平台网关 MUST 保持 SDK 原生 `Last-Event-ID` 与 HITL 语义

#### Scenario: B 档缺口平台建设

- **GIVEN** 会话-附件绑定、执行轨迹、导出任务、通知、偏好、监控 KPI、用户权限、统一错误码与分页
- **WHEN** 多个场景需要这些通用能力
- **THEN** 平台 MUST 提供统一接口，MUST NOT 由每个场景各写残缺实现
- **AND** 监控 KPI MUST 覆盖场景约定的完整指标集

#### Scenario: C 档场景插件

- **GIVEN** 研究任务状态机、计划确认、配置 schema、模板/数据源策略、报告版本/引用、事件映射
- **WHEN** 场景接入平台
- **THEN** 这些语义 MUST 以按 `sceneCode` 加载的插件形式保留
- **AND** 轻量场景后端 MUST 仅作过渡兼容层，MUST NOT 成为长期架构

#### Scenario: 上传下载边界

- **GIVEN** 不同场景产物为 DOCX / XLSX / PPT / 图片等
- **WHEN** 上传、解析、下载产物
- **THEN** 平台 MUST 统一 fileId 生命周期、解析状态回调、MIME 路由、会话绑定与产物清单
- **AND** 场景插件 MUST 只声明解析策略与产物组织，MUST NOT 重复实现传输存储

### Requirement: 智能体版本管理

平台 MUST 为智能体创建与更新生成版本记录，并支持按场景切换回历史版本；SDK 原地覆盖且无历史表，版本真源 MUST 在平台侧。

#### Scenario: 版本生成与存储

- **GIVEN** 智能体创建时归无归属作用域或目标场景，或已有归属的智能体发生一次配置更新
- **WHEN** 智能体创建或配置更新完成
- **THEN** 平台 MUST 生成 `vYYYYMMDD.N` 版本号并存入 `platform_agent_version` 表
- **AND** MUST 用 SDK export 归档含 skills/tools 绑定的完整快照包
- **AND** 版本号 MUST 由平台生成，MUST NOT 接受调用方传入
- **AND** 身份映射、版本记录与场景绑定 MUST 在同一数据库事务内提交
- **AND** 未绑定 ELLM 场景码的智能体 MUST 归入无归属作用域 `unscoped` 并照常记录版本与绑定

#### Scenario: 无归属作用域版本可被任意场景绑定

- **GIVEN** 某智能体未绑定 ELLM 凭证，其版本记录归属无归属作用域 `unscoped`
- **WHEN** 任意业务场景把该智能体的某个版本切换为生效版本
- **THEN** 平台 MUST 只新增该 `(scene_code, agent_code)` 绑定行，版本记录本身 MUST 保持 `unscoped` 归属
- **AND** 该场景的版本列表 MUST 同时返回自身场景与无归属作用域的版本
- **AND** 无归属作用域版本 MUST NOT 被复制成新的版本线，切换后仍可被其他场景绑定

#### Scenario: 场景版本列表

- **GIVEN** 一个 ELLM 场景码下绑定了多个 `agent_code`，每个 agent 各自持有多个版本与一条当前绑定
- **WHEN** 查询该场景的版本列表
- **THEN** 平台 MUST 返回该场景码下所有 `agent_code` 的版本与无归属作用域版本，并按创建时间排序
- **AND** 每条版本 MUST 带 `agent_code@version_no` 组合标识
- **AND** MUST 返回全部绑定记录集合（每条含场景码、`agent_code`、`version_no`），供前端按 `agent_code` 分别标注当前生效版本
- **AND** MUST NOT 只返回单条绑定，也 MUST NOT 让一个 agent 的当前版本代表整个场景

#### Scenario: 场景版本切换按 agent 独立

- **GIVEN** 场景绑定到多个 `agent_code`，各有自己的 `version_no`
- **WHEN** 把其中一个 `agent_code` 切换到历史版本
- **THEN** 平台 MUST 按版本号取回快照并通过 manage profile API 写回该 `agent_code`（含 skills/tools/config）
- **AND** 平台 MUST 只 upsert 该 `(scene_code, agent_code)` 的绑定行，同场景其他 agent 的当前版本 MUST 保持不变
- **AND** MUST NOT 用 SDK 包导入做原地回滚（包内 `sdk_agent_id` 已存在会被 SDK 判为 skipped 不覆盖）
- **AND** 切换 MUST 只影响目标场景与目标 agent，其他场景与其他 agent 不受影响
- **AND** database 模式下 MUST 依赖 Redis 广播热更，MUST NOT 重启进程

#### Scenario: 表结构初始化

- **GIVEN** 开发阶段平台元数据表可清空重建
- **WHEN** 平台仓储初始化
- **THEN** 平台 MUST 按 DDL 幂等建表（`CREATE TABLE IF NOT EXISTS`），表结构以 DDL 为唯一真源
- **AND** MUST NOT 在初始化流程中做列重命名或主键重建等运行期 ALTER 迁移

#### Scenario: 会话版本边界

- **GIVEN** 一个进行中的会话与一次版本切换
- **WHEN** 会话继续交互
- **THEN** 会话 MUST 按 `agent_code` 读取当前生效配置
- **AND** 若需会话级锁定版本，MUST 由平台另行提供绑定，本期默认不锁定

### Requirement: 智能体市场发布审核与审批人角色

平台 MUST 将配置版本与市场准入解耦：保存配置即产生版本快照，与审核无关；审核只决定智能体是否进入市场展示。`scene_code` 仅表达场景归属与 ELLM 凭证参数（无场景码为无归属作用域 `unscoped`），MUST NOT 作为市场可见性条件；智能体沿用原平台「创建即生效、默认开放访问」语义。发布 MUST 由创建者提交并经审批人（reviewer 角色）通过后才在市场展示。

#### Scenario: 发布提交与所有者校验

- **GIVEN** 智能体由用户 A 创建，且存在另一用户 B
- **WHEN** 用户 B 提交发布申请
- **THEN** 平台 MUST 返回 403，提示只有智能体创建者可以发布/撤回发布
- **AND** 用户 A 提交发布时部门、系统、业务条线、说明四项任一为空 MUST 返回 422
- **AND** 用户 A 填全四项提交后，审批记录 MUST 置为 `publish/pending`，市场行置为 `reviewing`
- **AND** 待审智能体 MUST NOT 出现在默认市场列表中
- **AND** 重新发布 MUST 复用同一 `(agent_code, publish)` 审批记录并回到待审，市场列表继续隐藏

#### Scenario: 审批通过上架与市场可见性

- **GIVEN** 某智能体存在待审发布申请
- **WHEN** 审批人通过该申请
- **THEN** 审批记录 MUST 置为 `approved`，市场行 MUST 置为 `published`，市场默认列表 MUST 展示该智能体
- **AND** 审批通过 MUST NOT 修改 SDK 智能体的运行态 `status`
- **AND** 同一申请再次审批 MUST 返回 409
- **AND** `GET /api/agent/market` 默认 MUST 仅返回 `published`，管理侧传 `status=all` MUST 可查询全部状态
- **AND** `GET /platform/agents` 与 `GET /platform/agents/{agent_code}` MUST 回传 `publish_status`（`not_submitted/pending/approved/rejected`）、`publish_info` 与 `review_reason`

#### Scenario: 审批驳回与理由

- **GIVEN** 某智能体存在待审发布申请
- **WHEN** 审批人驳回且未填写理由
- **THEN** 平台 MUST 返回 422
- **WHEN** 审批人填写理由后驳回
- **THEN** 审批记录 MUST 置为 `rejected` 并保存理由，市场行置为 `rejected` 且不对外展示
- **AND** 创建者 MUST 可通过智能体视图回读到驳回理由

#### Scenario: 审批人账号与角色管理

- **GIVEN** 平台请求携带 `X-User-ID` 标识当前用户
- **WHEN** 查询 `GET /api/agent/market/my-role`
- **THEN** reviewer 名单内用户 MUST 返回 `reviewer` 角色，其余用户返回 `user`
- **AND** 审批列表、审批通过/驳回、审批人名单读写 MUST 仅对 reviewer 开放，非 reviewer MUST 返回 403
- **AND** 审批人名单为空时 MUST 冷启动种子本地默认管理员 `admin`
- **AND** 删除或覆盖审批人名单导致名单为空 MUST 返回 409（至少保留一个审批人）

#### Scenario: 删除审批分流

- **GIVEN** 智能体未上架或发布申请被驳回
- **WHEN** 删除该智能体
- **THEN** 平台 MUST 直接真删 SDK 智能体并清理平台侧市场、审批、配置、凭证等关联记录
- **GIVEN** 智能体已上架（或发布审批已通过）
- **WHEN** 删除该智能体
- **THEN** 平台 MUST NOT 立即真删，而写入 `review_type=delete` 的待审记录，并在智能体视图回传 `delete_status=pending`
- **AND** 删除申请重复提交 MUST 幂等
- **AND** 审批人通过删除申请后 MUST 真删 SDK 智能体并清理平台关联记录；驳回后智能体 MUST 保留
- **GIVEN** 智能体发布审批仍在待审
- **WHEN** 删除该智能体
- **THEN** 平台 MUST 返回 409

#### Scenario: 市场侧收录入口

- **GIVEN** 管理员/审批人（reviewer）浏览智能体市场，普通用户浏览同一页面
- **WHEN** 查看市场卡片操作
- **THEN** 仅 reviewer MUST 可见并可执行「收录」，普通用户 MUST NOT 看到收录入口，直接调用收录接口 MUST 返回 403
- **AND** 收录弹窗 MUST 仅支持选择模板类型：单个智能体（`agent`）与编排（`orchestration`）
- **AND** 单个智能体模板 MUST 以当前智能体为来源并校验其未被编排引用（被引用时返回 422）；编排模板 MUST 选择已有编排 intent 并校验为可配置模式
- **AND** 单智能体模板 MUST 引用来源 `source_agent_code` 与展示元数据（名称/说明/分类/启用/排序）；编排模板 MUST 保存意图元数据与成员基础配置快照（MUST NOT 含技能、工具绑定与凭证）及主控来源映射
- **AND** 模板列表 MUST 返回模板类型、分类、模式、成员数量与来源信息，分类接口 MUST 返回分类数组
- **AND** 智能体开发页 MUST 以编排集合折叠展示被引用成员，MUST NOT 提供旧专家团/团队入口；删除被编排引用智能体 MUST 返回 409

#### Scenario: 使用模板整组复制

- **GIVEN** 某启用模板为单个智能体或编排
- **WHEN** 任意用户点击「使用模板」
- **THEN** 单个智能体模板 MUST 复制来源配置为一个归属当前用户的无归属作用域 `unscoped` 新智能体
- **AND** 编排模板 MUST 按成员快照为每个成员创建当前用户的新智能体，并重建意图与 `sub_agent_names`/主控映射，引用 MUST 重映射为新 `agent_code`
- **AND** 全部副本 MUST 生成新的 `agent_code` 并记录首版本，原智能体、意图与历史版本保持不变
- **AND** 编排模板使用失败 MUST 回滚本次创建的意图与成员智能体
- **AND** 使用模板 MUST NOT 复制源智能体的技能、工具绑定与凭证，避免绕过 SkillHub/工具权限，由使用者按自身权限配置
- **AND** 已下架模板 MUST 不出现在模板列表，使用 MUST 返回 404

#### Scenario: 空市场与空列表

- **GIVEN** 市场、模板、编排或审核列表当前没有任何记录
- **WHEN** 前端请求对应列表接口
- **THEN** 后端 MUST 返回 200 与空集合（`items`/`agents`/`reviews` 为空数组，`total=0`）
- **AND** 前端 MUST 展示空状态，MUST NOT 将空集合判定为请求失败或弹出失败提示

### Requirement: 原平台能力看齐

平台 MUST 按原平台后端证据迁移可看齐的能力；原平台无后端依据的能力 MUST 标注为场景新增并单独决策，不得冒充看齐原平台。

#### Scenario: 有后端证据的能力

- **GIVEN** 运营报表、用量统计、知识库与跨知识搜索、文档上传解析、产物打包下载、审批人角色白名单
- **WHEN** 迁移到平台
- **THEN** 这些能力 MUST 按原平台路由与服务口径迁移
- **AND** 验收 MUST 引用原平台后端证据，不得仅引用前端页面

#### Scenario: 无后端证据的能力

- **GIVEN** 研究报告管理、成果模板、数据源启停、通知公告、用户偏好后端、通用管理员权限配置、完整研究任务两段式状态机
- **WHEN** 规划场景接入
- **THEN** 每项 MUST 在 `tasks.md` 标注为场景新增并明确自建或放弃
- **AND** MUST NOT 以「原平台已有」为理由跳过取舍

### Requirement: 外部研究引擎边界

外部深度研究引擎 MUST 作为算法参考或独立服务接入，MUST NOT 成为平台内部底座或默认 compose 服务。

#### Scenario: 引擎定位

- **GIVEN** deer-flow 等 LangGraph 研究后端
- **WHEN** 接入深度研究场景
- **THEN** 其编排、搜索工具、报告持久化能力 MUST 仅作为实现参考或经平台适配层调用
- **AND** MUST NOT 并入平台默认 compose 四服务，MUST NOT 共享平台数据库表结构

#### Scenario: 协议与身份隔离

- **GIVEN** 外部引擎使用非 AG-UI 事件与非 GUWP 身份头
- **WHEN** 平台调用该引擎
- **THEN** 事件 MUST 经平台映射为 AG-UI 后再转场景事件
- **AND** 身份 MUST 由平台以 GUWP 映射后的合规上下文传递，MUST NOT 直接透传 `X-User-Info` 等旧头
