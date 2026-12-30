# agent_configs 配置目录说明

本目录是运行时配置的**单一真源**，经 `BAGENT_CONFIG_DIR` 注入（`bocom-starter/main.py`）。
路径解析统一走 `bocom-agentscope/src/config_runtime/config_paths.py`：

- `resolve_asset(*parts)`：按名读取的单文件资产，宿主根优先、缺失回落 SDK 默认根
- `resolve_asset_dir(*parts)`：整目录择一（`tool/mcp/`、`skills/`），不合并两棵树
- 改动本目录结构时，必须同步修改加载代码锚点与契约测试（`tests/test_config_root.py`）

## 目录结构

```
agent_configs/
├── agents.yml # Agent 注册表：chat_assistant / leave_assistant / bull_expert / bear_expert
├── skills.yml # 技能注册表（真源）：只有在此注册的技能才会被加载
├── hitl/ # 人机确认域
│ └── hitl-policy.yaml # 业务策略（【单一真源】默认自动加载；原 SDK 内置底座已移除）
├── tool/ # 工具域
│ ├── mcp/ # MCP server 配置，目录内 *.json 动态全量加载
│ └── tool_name_mapping.json # 工具英文 ID → 中文展示名
├── intents/ # 输入理解域（意图识别 + 问题改写 + 画像）
└── skills/ # 技能包目录，由 skills.yml 的 skill_dir 字段驱动
```

## intents/ 输入理解域

| 文件 | 作用 | 加载代码 | 热更新 |
|---|---|---|---|
| `intent_definitions.json` | 意图字典（树形意图类型 + 典型问句） | `intent/config/__init__.py` → bootstrap | 是 |
| `intent_skill_mapping.json` | 意图 → 技能路由及优先级 | `skill_mapper.py` / `file_provider.py` | 是 |
| `intent_classification_prompt.md` | 意图识别提示词（单/多意图同一份，file 模式） | `classifier.py` | 否（懒加载缓存） |
| `rewriter_prompts.md` | 问题改写提示词（指代消解/追问合并） | `context_enricher.py` | 否（懒加载缓存） |
| `semantic_correction.json` | 改写管线-语义纠错词表（错别字/合规替换） | `semantic_corrector.py` | 否（管理态热更新优先） |
| `term_normalization.json` | 改写管线-术语标准化词表 | `term_normalizer.py` | 否（管理态热更新优先） |
| `profile_schema.json` | 用户画像 schema（字段/抽取提示词/注入模板） | `user_profile.py`（统一入口 `resolve_profile_schema_path`，`PROFILE_SCHEMA_PATH` 可覆盖） | 否 |

## tool/ 工具域

- `mcp/*.json`：动态枚举加载，每个文件是一个 MCP server bundle（`mcpServers` schema），**一个 MCP 一个 JSON 文件**。
  - 业务 MCP 7 个：`audit_report`（原 `mobile-bank`，改名并换测试环境地址）/ `nfds-aiscene` / `nfds-aiscene-pam` /
    `tpss-bmps` / `in-line-tool-gateway` / `zwbl-1` / `MNITqueryCuslnfoOnline`，按 SDK `baseUrl` + `type: streamable_http` 声明；
    行内网关类（后 3 个）带 `agent-key` 与 `guwp-token: __GUWP_TOKEN_DYNAMIC__` 占位符（请求期换真实令牌）。
    原 `custom_business_mcps.json` 已删除（4 条合一文件，与单文件重复定义）；
  - `browser_use.json`：Playwright stdio MCP，需部署镜像安装 Node.js/npx 后把 `isActive` 改为 `true`；
  - `_env_mcps.json`：启动期由 `EnvMcpConfigStartup` 按 `.env.sit`/`.env.prd` 渲染的生成文件
    （`euvd-memory` / `amap`），不入库；`euvd-memory` 使用 SDK 原生 `__GUWP_TOKEN_DYNAMIC__`
    占位符实现请求期 token 与上下文头注入。**注意：记忆功能实际走 SDK 原生 `MemoryMiddleware`
    （见下文记忆配置节），`MEMORY_MCP_*` 仅在显式配置时才生成该 MCP 条目，默认不产出。**
- `tool_name_mapping.json`：MCP 工具/本地工具/技能名的中文展示映射（`tool_display.py`）

## 记忆配置（`agents.yml` 的 `memory` 块）

```yaml
- name: chat_assistant
  memory:
    injection_enabled: true # 必填：是否检索并注入记忆
    extraction_enabled: true # 必填：是否按轮数触发提取
    update_rounds: 3 # 触发阈值，同时是提取窗口大小
    top_k: 5 # 检索返回条数
    memory_prompt: "" # 仅首次注册时下发平台
```

- **条目没有 `memory` 块 = 该 agent 不启用记忆**；有块但缺开关/未知键/数值越界 → 启动报错。
- **改这里必须重启进程**：记忆策略在启动时读入内存，运行期不随热更新变化。
- **支持范围**：仅 `SINGLE_AGENT` / `SUPERVISOR` / `TODO_LIST` 会产生记忆；`ROUTING` /
  `PIPELINE_*` / `DEBATE` / `MSGHUB` 的回复由子 Agent 直接产出，不经过主 Agent，故不计数、不提取。
- 全局参数（平台环境/凭证、`MEMORY_AGENT_PLAT`、静默阈值、扫描间隔、token 预算）
  在 `.env` 的 `MEMORY_*` 段，开关为 `MEMORY_ENABLED`。
- 会话状态存 MySQL 表 `memory_session_states`，随会话删除一并清理；注册记录在
  `memory_agent_callers`。

## skills/ 技能包

每个子目录一个技能，入口为 `SKILL.md`（frontmatter 元数据 + 正文操作指引），**仅注册进 `skills.yml` 的才会生效**：

- 分析类 12 个：估值/财务/经营/行业/舆情/技术/资金/龙虎榜/研报/事件 + 综合诊断 + 策略整合
- 工具类 3 个：`card_interaction`（交互卡片）、`chart_renderer`（图表）、`leave-management`（请假）
- 脚本类 0 个：`stock-monitor-skill`（daemon 型脚本）已按《本地沙箱过渡期安全改造方案》删除；
  过渡期不允许脚本型技能（准入策略见该方案 §8）

## 热更新范围（runtime_control/sources.py）

**监听**：`agents.yml`、`skills.yml`、`tool/mcp/*.json`、`skills/*/SKILL.md`、`intents/intent_definitions.json`、`intents/intent_skill_mapping.json`

**不监听（改后需重启或走管理态下发）**：`hitl/hitl-policy.yaml`、`intents/profile_schema.json`、`intents/semantic_correction.json`、`intents/term_normalization.json`、各 `*.md` 提示词、`tool/tool_name_mapping.json`；`agents.yml` 的 **`memory` 块**虽在监听范围（文件改动会触发工厂重建），但记忆策略只在启动时读一次，**改后必须重启**

## 与风险相关内容的边界

- **HITL 工具确认**（工具调用风险闸门）→ `hitl/hitl-policy.yaml` 是**单一真源**（原 SDK 内置 `default-policy.yaml` 已移除，通用底座规则已迁入本文件：只读放行/写入确认/删除·转账·支付强制确认），文件**默认自动加载**；需改用其他路径时才设 `HITL_POLICY_FILE`
- **场景拒答 / 数美审核**（src/risk/）→ 配置在 **DB 表**（`refuse_scene_config` 等）+ 环境变量，**不在本目录**（敏感词拒答已随 RAG/word_reject 模块下线，2026-10-28）
- **合规话术替换** → 并在 `intents/semantic_correction.json` 的 `compliance_map`（与错别字纠错同一文件，不拆分）

## 维护约定

- 新增技能：建 `skills/<dir>/SKILL.md` + 在 `skills.yml` 注册（只建目录不生效）
- 新增 MCP server：`tool/mcp/` 下加 `*.json` 即被动态加载
- 禁止把示例/草稿文件直接放枚举目录（会被动态加载进运行时）

---

## 意图配置字段级说明书

> 读者：需要改意图配置但“看不懂字段含义”的开发/运维。
> 一条用户消息的完整链路：① 改写管线 → ② 意图分类 → ③ 技能路由 → ④ 策略执行。
> “②分类”与“④编排”由 `intent_definitions.json` 驱动，“③路由”由 `intent_skill_mapping.json` 驱动，
> 其余文件是各环节的词表、提示词。

### 0. 链路总览

```
用户输入
  ▼
① 改写管线（rewriter_prompts.md + semantic_correction.json + term_normalization.json）
  │ 语义纠错（typo_map/compliance_map）→ 术语标准化（五类词表）→ 上下文改写（指代消解/追问合并）
  ▼
② 意图分类（intent_classification_prompt.md + intent_definitions.json 生成意图列表与示例；
  │ 单/多意图判定由同一份提示词完成，一次调用返回 intents 数组）
  │ 单意图：必须下钻到叶子 intent_type；多意图：拆成多个子意图（ENABLE_MULTI_INTENT 开关）
  ▼
③ 技能路由（intent_skill_mapping.json）：意图 → skills + 三级优先级 → 组装执行提示词
  ▼
④ 策略执行（intent_definitions.json 的 pattern_type/sub_agent_names 决定编排方式）
```

### 1. intent_definitions.json —— 意图字典（②分类 + ④编排的唯一依据）

- 顶层结构：`{"intents": [<根节点>, ...]}`，当前 13 个根节点；树形点分编码（如 `DIAGNOSIS` → `DIAGNOSIS.VALUATION`）
- 父节点仅做分组，**叶子才是可被 LLM 输出/可路由的意图**
- 节点公共字段：
  - `intent_type`：唯一编码（点分，须全大写、层级间用 `.`）
  - `intent_name`：中文名；`category`：分组名
  - `description`：语义描述，**进入分类提示词**，改它直接影响分类准度
  - `typical_questions`：典型问句（部分节点），进入提示词作 few-shot 示例
  - `children`：子树
- 编排字段（仅多 Agent 意图使用，如 `MULTI_AGENT_DEMO`/`TASK.DECOMPOSE`/`CONSULT.PARALLEL`）：
  - `pattern_type`：编排策略枚举。`null`/省略 = 单 Agent（注册回落 `SINGLE_AGENT`）；`MSGHUB` = 多智能体群聊；`TODO_LIST` = 多步骤任务拆解；`PIPELINE_PARALLEL` = 多视角并行；`A2A_AGENT` = 远端 A2A 代理（运行时由 `app/main.py` 注入，**不在本文件配置**）
  - `sub_agent_names`：参与编排的 Agent 名列表，**必须与 agents.yml 的 `agents[].name` 一致**
  - `max_rounds`：MSGHUB/TODO_LIST 的轮数上限
- 特殊节点：`GENERAL_ADVICE`（兜底，分类失败/金融不合规内容落这里，勿删）；`CHAT`（闲聊）；`A2A.CREDIT_QUERY`（静态示例，实际路由配置运行时注入）
- 约束：分类提示词强约束 LLM“必须下钻到叶子、精确使用列表内编码、否则用 GENERAL_ADVICE”

### 2. intent_skill_mapping.json —— 意图→技能路由（③）

- 顶层：`_description`、`_version`、`mappings`（列表）、`skill_definitions`（字典）
- `mappings` 条目字段：
  - `intent_type`/`intent_name`：与 intent_definitions.json 的叶子对应（个别历史条目如 `QUERY.MARKET.REAL_TIME` 在字典树中已不存在，file 模式下分类不会产出该编码，可清理）
  - `description`：该意图下技能组合的用途说明
  - `skills`：技能名列表（技能名 = skills.yml 的 `name`）
  - `strategy_priority`：三级优先级 `core`（主要）/`secondary`（辅助）/`supplementary`（补充），决定技能提示词在最终执行提示词中的组装权重与顺序
  - `typical_questions`：该意图典型问句
- `skill_definitions`：技能字典（key=技能名），字段 `name`（中文名）/`description`（能力描述）/`dimensions`（分析维度）/`mcp_tools`（可用工具），供策略层组装技能提示词

### 3. 双文件规范（改意图配置必读）

- 新增意图 = intent_definitions.json 加节点（含 typical_questions 提升分类准度）+ intent_skill_mapping.json 加映射条目（skills + strategy_priority），**两者缺一不可**
- 编排意图还要加：`pattern_type` + `sub_agent_names`（Agent 名必须在 agents.yml 存在）+ `max_rounds`
- 两文件都在热更新监听范围内（改后自动生效），其余 intents/ 文件生效方式见第 7 节

### 4. 两个提示词 md（①改写 + ②分类）

- `intent_classification_prompt.md`：意图分类提示词模板（单/多意图判定同一份提示词完成，输出 `intents` 数组）。占位符 `{intent_list}`（由 intent_definitions.json 自动渲染）、`{few_shot_examples}`（由 typical_questions 生成）。**file 模式加载；database 模式本文件不生效**（提示词由管理态 `intent_recognition_config` 下发）
- `rewriter_prompts.md`：上下文改写提示词（指代消解/追问合并/时间优先，`context_enrichment` 段）。纠错与术语标准化是规则驱动，不用 LLM 提示词
- 两个文件均为懒加载缓存且不在热更新监听范围：**改后重启生效**

### 5. semantic_correction.json / term_normalization.json —— 改写管线词表（①）

- `semantic_correction.json`：`typo_map`（错别字→正确写法）+ `compliance_map`（敏感/夸大表述→合规替换）。本文件是真相源；缺失/解析失败回退代码内置默认映射；**管理态热更新（configType=semantic_correction）优先于本文件**
- `term_normalization.json`：按 category 分五组（`trade` 交易/`market` 市场/`product` 产品/`indicator` 指标/`context` 上下文），条目 `{user_term, standard_term, context_required?}`；`context_required=true` 的 standard_term 含 `<CONTEXT_PRODUCT>` 等占位符，运行时从会话上下文解析替换
- 两文件不在热更新监听范围：**改文件重启生效；线上变更走管理态下发**

### 6. profile_schema.json —— 用户画像（停用功能预留）

- 结构：`profile_fields`（分组树：basic_info/risk_style 等 → `fields{type/label/description}`）、`extraction_prompt_template`（`{user_message}`/`{assistant_response}`/`{fields_description}` 占位符）、`injection_template`（`{formatted_fields}`/`{guidelines}`）、`importance_rules`（high/medium/low 阈值 + 意图关键词）、`field_count_config`、`extraction_keywords`（关键词→画像取值映射）
- 开关：`ENABLE_USER_PROFILE`（当前默认 false，MySQL 化阶段禁用）；路径可由 `PROFILE_SCHEMA_PATH` 覆盖；**改后重启生效**

### 7. 生效方式速查（改哪个文件后怎么生效）

| 文件 | 生效方式 |
|---|---|
| agents.yml / skills.yml / tool/mcp/*.json / skills/*/SKILL.md | 热更新（FileWatchSource 自动监听） |
| intent_definitions.json / intent_skill_mapping.json | 热更新 |
| semantic_correction.json / term_normalization.json | 重启，或管理态下发（管理态优先） |
| profile_schema.json | 重启 |
| intent_classification_prompt.md / rewriter_prompts.md | 重启 |
| hitl/hitl-policy.yaml / tool/tool_name_mapping.json | 重启 |

### 8. 典型操作 HOWTO

1. **新增业务意图**：intent_definitions.json 对应分组下加叶子（intent_type/intent_name/description/typical_questions）→ intent_skill_mapping.json 加条目（skills 选已有技能、配 strategy_priority）→ 热更新自动生效；需要新技能时先建 `skills/<dir>/SKILL.md` + skills.yml 注册 + mapping 的 skill_definitions 补定义
2. **调整某意图用哪套技能/优先级**：只改 mapping 的 `skills`/`strategy_priority`（热更新）
3. **新增错别字/合规词替换**：semantic_correction.json 对应 map 加一条 → 重启（或管理态下发）
4. **新增术语标准化**：term_normalization.json 对应 category 加 `{user_term, standard_term}` → 重启
5. **调整分类判定口径**：改 intent_definitions.json 的 description/typical_questions（热更新），或改 intent_classification_prompt.md（重启）
6. **排查“某意图为何被分错”**：先看 definitions 树叶子编码与 typical_questions → 再看 mapping 条目与技能定义是否缺 → 最后看分类提示词渲染结果（日志）
