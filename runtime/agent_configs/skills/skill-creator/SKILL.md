---
name: skill-creator
description: 当用户要求创建、编写、整理或上传一个技能（Skill）时使用。指导产出符合平台规范的 SKILL.md 与配套脚本/参考资料，并通过 platform_create_skill 与 platform_bind_skill 落地并绑定到智能体。
---

# 技能创建指南

技能（Skill）是给智能体加载的操作规范与配套资源包，核心文件是 `SKILL.md`。
当用户提出"帮我做一个技能""把这个流程沉淀成技能""给某个智能体加一个技能"时，
按本指南执行。

## 技能结构

```text
<skill-code>/
├── SKILL.md              # 必需：frontmatter（name、description）+ 正文操作指引
├── scripts/              # 可选：可执行脚本（skill 内脚本在 workspace 中调用）
├── references/           # 可选：接口说明、字段字典等参考资料
└── assets/               # 可选：模板、示例文件
```

### SKILL.md 规范

- frontmatter 必须有 `name`（与 `skill_code` 一致，字母/数字/下划线/短横线）与 `description`（说明**何时触发该技能**，写清适用场景与触发关键词）。
- 正文必须是可执行的步骤指引：输入要求、调用顺序、工具/脚本用法、输出格式、错误处理与禁止事项。
- 涉及脚本时写明调用命令（如 `bash scripts/xxx.sh "<参数>"`），并确保脚本不依赖未说明的环境。

## 创建流程

1. 明确用户要解决的问题、触发条件、输入输出与需要的配套脚本/参考资料。
2. 先在对话中给出技能目录结构与 SKILL.md 草稿，确认无误后调用工具落盘：
   - 从零创建：调用 `platform_create_skill`，传入 `skill_code`、`skill_name`、`description`、`content`（SKILL.md 正文）以及可选的 `files`（`path` + `content` 数组）。
   - 复用市场技能：先用 `platform_list_skill_hub` 搜索、`platform_get_skill_hub` 读取正文，再决定安装（`platform_install_skill`）或作为参考改写。
3. 创建成功后，技能保存在当前用户的私有技能空间（不影响公共技能库与其他用户）；如用户要求给某个智能体启用，调用 `platform_bind_skill`（`action=bind`）绑定；不再需要时用 `action=unbind` 解绑。
4. 可用 `platform_list_skills` 查看当前用户可用技能，用 `platform_get_skill` 读取技能正文与配套文件。
5. 私有技能仅保存在当前用户自己的技能空间，不会进入公共技能库，也不提供由本平台发布到市场的入口。
6. 技能创建完成后，向用户说明技能编码、触发方式与已绑定的智能体。

## 注意事项

- 不要编造技能市场里不存在的技能名；先搜索再读取。
- 技能编码必须唯一，与已有私有或公共技能重名时先与用户确认改用新编码。
- 禁止在技能中写入硬编码凭据、内网不可达地址或越权操作。
