# 规格增量：会话归档版本化与原子提交

## ADDED Requirements

### Requirement: 归档写入版本化与原子提交
系统 MUST 将一次 stage-out 的文件集合写入独立未提交版本，只有全部文件
写入成功后才原子发布为当前版本；发布失败或中途异常 MUST 丢弃未提交版本
并保持上一提交版本完整可读。

#### Scenario: stage-out 中途失败不污染旧归档
- GIVEN 会话已有上一提交版本的归档文件
- WHEN 本次 stage-out 写入部分新文件后失败
- THEN 旧提交版本的文件与列表 MUST 保持不变
- AND 已写入的未提交新文件 MUST 对 stage-in/读取不可见

#### Scenario: 成功提交替换完整文件树
- GIVEN 会话旧归档包含已删除或已变更的文件
- WHEN 新快照全部写入并成功提交
- THEN 读取 MUST 只看到新快照文件集合
- AND 旧版本中已删除的文件 MUST 不再出现在列表与读取结果中

### Requirement: 读取始终解析单一提交版本
系统 MUST 让 `get/list/delete` 以 `.current` 指针解析到的单一版本为读取/
修改对象；不存在 `.current` 时 MUST 返回空归档，不得混读不同版本的文件。

#### Scenario: 并发未提交版本互不影响
- GIVEN 同一会话键同时存在两个未提交写入器
- WHEN 其中一个提交而另一个中止
- THEN 读取 MUST 只看到已提交写入器的文件

#### Scenario: 新会话键首次读取为空
- GIVEN 会话键从未提交过任何版本
- WHEN 调用 `list` 或 `get`
- THEN 返回空列表与 `None`，不报错
