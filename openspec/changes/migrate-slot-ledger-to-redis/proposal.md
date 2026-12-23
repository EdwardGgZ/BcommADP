# Change: 平台多副本槽位账本迁移到 Redis

## Why

当前 `SlotPool` 的槽位状态、槽位内会话、粘滞归属与场景容器占用计数全部保存在
平台进程内存。平台单副本运行时没有问题；一旦按多副本部署（K8s `replicas > 1`
或滚动升级时新旧 Pod 短暂并存），各副本各自维护一份槽位表，会出现：

- 同一槽位被不同副本同时分配给不同用户；
- 一个副本归还清空槽位时误删另一副本会话文件；
- 场景 `containers` 配额计数只在单副本内生效；
- DEGRADED / 重建状态不可见，跨副本继续错误复用。

因此需要把槽位账本从进程内存迁移到 Redis，使所有副本共享同一份原子、带租约
的槽位状态；本地单副本与测试继续使用内存实现作为同一账本接口的等价后端。

## What Changes

- 新增 `SlotLedger` 端口与内存 / Redis 两个实现，统一封装槽位状态机、会话
  元数据、槽位锁（租约）、配额计数与跨副本原子转移。
- `SlotPool` 改为只负责会话文件搬运与归还闸门编排，状态读写全部委托
  `SlotLedger`；槽位提交/归还/回收/重建通过带 token 的槽位锁保证跨副本互斥。
- 会话元数据（`user/agent/workspace_id`）随槽位账本存储，支持任一平台副本
  在会话归还时通过 ledger 定位并恢复 workspace 完成 stage-out/清空。
- 槽位长 run 保活补齐：`SlotReleaseMiddleware` 的刷新同时触达槽位账本
  `last_active`，避免跨副本 sweeper 回收活跃槽位。
- 配置项新增 `ADP_SESSION_SLOT_LEDGER`（默认 `redis`，测试可设 `memory`）、
  Redis 连接复用平台既有 `REDIS_HOST/PORT/PASSWORD/DB`，并支持槽位锁 TTL。
- 补齐内存与 Redis 双实现一致性测试、双副本多账本共享状态与并发占位测试；
  更新环境配置示例与部署文档。

## Impact

- 适配层：`src/bocomadp/adapters/bocomagent/session_slot/slot_ledger.py`（新增）、
  `slot_pool.py`、`session_slot_workspace.py`、
  `src/bocomadp/adapters/bocomagent/workspace/slot_release.py`。
- 配置：`deploy/.env.example`、`deploy/.env.prd`；本地 `deploy/.env` 默认复用
  compose Redis（不提交）。
- 测试：`tests/test_bocomadp_slot_pool.py`、`tests/test_bocomadp_session_slot_workspace.py`、
  `tests/test_bocomadp_slot_ledger.py`（新增）。
- 不改 SDK whl、不改框架运行态与 6 张管理态表结构；单副本本地启动路径保持
  可用。
