# 实施清单

- [x] 开变更并写 design/spec（容器=并发模型、变量收敛、实例分析）
- [x] 配置层 `config.py`：收敛为 max_containers / debug_containers / per_user_sessions + ENV 默认值
- [x] 并发真源 `concurrency_config.py`：场景字段收敛为 containers、统一容量校验、热层与迁移
- [x] HTTP 契约 `products/usage.py`：请求/响应字段收敛
- [x] 容器池 `slot_pool.py` / `session_slot_workspace.py`：按 owner + 配额分配、粘滞、全预热参数化
- [x] 闸机 `chat_concurrency_guard.py`：保留用户维度 + 容器配额闸门接入
- [x] 部署参数 `deploy/.env*` 与 AGENTS.md 文档同步
- [x] 更新并发/槽位/闸机相关测试
- [x] 全量验证（pytest / compileall / openspec validate / SDK 边界）
- [ ] 分批提交（中文提交信息）
