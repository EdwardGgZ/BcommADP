# 实施清单

- [x] 调研调用链并开 openspec change
- [x] 按发布状态分流沙箱池（会话创建判定 + session_targets + workspace 归属 + 调试池容量）
- [x] 职责角色模型（roles 真源 + reviewer 兼容 + admin/reviewer 两类身份 + owner 例外）
- [x] 精品上架（featured 字段 + reviewer 接口 + featured 查询）
- [x] 权限口径：模板收录/导入仅审核员管理员，导出按 owner（审核员管理员可任意）
- [x] 权限管理页补齐添加用户/清空角色/普通用户搜索/三身份单选，首次 token 登录自动登记用户
- [x] 前端权限管理与入口改造（角色接口 + 菜单权限点）
- [x] 跨服务配置迁移（导出 owner 门禁 + 导入草稿态 + 审批生效并发 + 生产关闭开发者提交发布）
- [ ] 全量验证与回归（pytest / 构建 / 接口冒烟 / 浏览器 UI）
- [x] 业务池按 `user::owner` 恢复用户级物理隔离（配置键/物理键分离，skills 仍 agent 级）；总容器配额作为审核期预算校验；调试池大小/并发在运维管理配置
