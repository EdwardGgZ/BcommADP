# Design: 会话归档版本化与原子提交

## 1. 存储布局

会话归档键 `key`（`tenant/agent/user/session`）下使用隐藏命名空间：

```text
<key>/.versions/<version_id>/<relative-path>   # 版本文件树
<key>/.current                                 # 当前提交版本 ID（指针对象）
```

隐藏段以 `.` 开头，不满足相对路径白名单 `_SAFE_SEGMENT`，用户文件不可能与
内部元数据冲突。`begin_write(key)` 分配唯一 `version_id`，写入器 `put` 只
写 `.versions/<version_id>/` 下对象，不影响 `.current`。

## 2. 原子提交与失败语义

- `commit()`：先读取发布前的当前版本指针，再原子发布 `.current` 为新版本；
  指针切换成功即置为已提交，随后仅尽力清理上一已提交版本，清理失败只记录
  告警、不使提交失败（`commit` 后写入器不可再写）。
- `abort()`：删除本次 `.versions/<version_id>/`；已提交后调用为 no-op，
  不会删除刚发布的当前版本；`.current` 未变化时旧版本仍完整可读。
- 清理目标仅为“上一已提交版本”，不扫描删除其它版本目录：并发未提交写入器
  的版本不会被先提交者误删，避免后提交者发布空版本。
- `LocalDirArchiveStore`：`.current` 先写同目录临时文件再 `os.replace` 原子
  替换；版本目录互不覆盖。
- `S3ArchiveStore`：`.current` 为对象 Put 覆盖（S3 单对象更新原子）；版本
  文件位于独立前缀，提交后按前缀清理旧版本对象。
- 读取（`get/list`）每次解析 `.current` 到单一版本并只读该版本；若 `.current`
  不存在视为空归档。

## 3. 调用方改造

- `SlotPool._stage_out_session` 的本地默认路径收集工作区文件写入 writer，
  成功后 commit；异常 `BaseException` 路径 abort 后上抛，由 `SlotPool` 将
  槽位转 DEGRADED。
- `SessionSlotWorkspace._stage_out_via_backend` / `_stage_out_local_files`
  同样经 writer 写入沙箱文件树，保证 K8s 后端 stage-out 原子化。
- stage-in 仍通过 `list/get` 读取当前提交版本，无需感知版本路径。

## 4. 兼容与风险

- 直接 `put/get/list/delete` 保留原有语义并透明映射到当前版本：首次 `put`
  自动创建初始版本并发布，之后写入当前版本；`delete_prefix` 删除整个会话
  键（含所有版本与指针）。
- 旧归档若没有 `.current` 会视为空；原型环境无存量生产数据，切换随适配层
  部署完成。若需兼容旧裸文件布局，可在后续单独迁移工具中处理。
- 进程崩溃遗留的未提交版本不再由后续提交自动删除（避免误删并发活跃写入），
  仅占用隐藏版本前缀空间，不影响读取；可由存储生命周期策略或运维清理。
- stage-out 异常路径的 `abort()` 失败只记录告警，不覆盖原始失败原因。
