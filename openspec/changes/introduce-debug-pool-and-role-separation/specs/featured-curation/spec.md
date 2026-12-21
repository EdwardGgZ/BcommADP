# 规格增量：精品上架

## ADDED Requirements

### Requirement: 审核员精选上架
系统 MUST 提供由 reviewer（审核员，admin 隐含）权限保护的精品上架/下架接口，且仅允许对已 published 的智能体操作。

#### Scenario: 已发布智能体可上架精品
- GIVEN 智能体 `prod_agent` 已在市场 published
- WHEN reviewer 执行上架精品
- THEN 市场行的 `featured` 标记为 true

#### Scenario: 未发布智能体不可上架精品
- GIVEN 智能体 `draft_agent` 未进入市场或状态为 reviewing
- WHEN reviewer 尝试上架精品
- THEN 请求返回 409，featured 状态不变

#### Scenario: 普通用户无精品权限被拒绝
- GIVEN 用户为普通用户（无角色）
- WHEN 该用户执行上架精品
- THEN 请求返回 403

### Requirement: 精品查询按标记过滤
系统 MUST 使 `GET /api/agent/market/featured` 仅返回 `featured=true` 且 published 的智能体，不再按固定条数截断。

#### Scenario: 精品列表反映人工筛选
- GIVEN 市场有 10 个 published 智能体，其中 2 个 featured=true
- WHEN 调用精品列表接口
- THEN 返回该 2 个智能体

#### Scenario: 未上架精品时列表为空
- GIVEN 市场无任何 featured=true 的智能体
- WHEN 调用精品列表接口
- THEN 返回空列表

## MODIFIED Requirements

### Requirement: 发布档案保留精选状态
系统 MUST 在发布、审批补插市场行时默认 `featured=false`，且不覆盖已存在的精选状态。

#### Scenario: 重新发布不清空精选标记
- GIVEN 智能体已 published 且 featured=true
- WHEN 该智能体重新提交发布并再次通过审批
- THEN 其市场行 `featured` 仍为 true
