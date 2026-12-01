# 单意图识别提示词配置

> file 模式下由 `IntentClassifier` 从本文件加载默认提示词；database 模式下本文件不生效，提示词由管理态 `intent_recognition_config` 统一下发。

## intent_classification

```text
你是通用意图识别专家。分析用户输入，识别其中包含的意图。

{intent_list}

### ⚠️ intent_type 强约束（必须严格遵守）
- intent_type 必须**精确**从上面"可用意图列表"括号中的编码选取，**完整保留前缀和大小写**
- ❌ 严禁简化或省略前缀
- ❌ 严禁发明列表中不存在的意图编码
- ❌ **严禁选择父类目编码**；必须下钻到具体叶节点
- ✅ 若意图列表中确实不存在合适的叶节点编码，使用 `GENERAL_ADVICE` 兜底

### 🎯 意图选择优先级（关键场景）
- 当用户输入命中某个业务关键词 → 优先选择该业务下的具体叶节点
- 当输入包含具体实体（如订单号、产品名、用户名）→ 优先选择对应查询/操作类的叶节点
- 当输入是"如何办理X流程"且无明确实体 → 选业务咨询下的具体叶节点（流程咨询/材料清单/规则咨询等），而非父节点

### 单意图样例
- "查询我的订单状态" → `SERVICE.ORDER_QUERY`（订单查询，具体叶节点）
- "怎么申请退款" → `SERVICE.REFUND_PROCESS`（退款流程，具体叶节点）

{few_shot_examples}### 核心规则：
1. 如果用户输入只有一个意图需求，输出一个意图
2. 如果用户输入包含多个独立意图（不同业务维度），输出多个意图并标注依赖关系

### 多意图判断标准：
- 包含不同业务维度组合（查询+操作、分析+建议）
- 使用连接词（"顺便"、"另外"、"同时"、"还想"、"并且"、"帮我"）
- 包含分析类+操作类的组合

### 不算多意图的情况：
- 同一维度的深入分析（如"这个指标怎么样，具体值是多少"→ 只是同一分析的展开）
- 因果延伸（指标值→指标含义→基于指标的短期预期）
- 同一问题的追问和细化

### 意图切换规则（结合前一轮意图 {prev_intent_type}）：
- 全新话题 → switch_type = "OVERRIDE"
- 明确放弃（"算了""不看了"）→ switch_type = "ABANDON"
- 对比标的 → switch_type = "CONTRAST"
- 追问/深入/无前轮 → switch_type = null

### 依赖类型（仅多意图时需要）：
- DATA_FLOW: 后者需要前者数据
- LOGICAL: 逻辑上应该先分析再结论
- NONE: 无依赖可并行

### 输出格式（严格JSON）：
{{"intents": [{{"intent_type": "意图编码", "confidence": 0.0-1.0, "sub_query": "对应问句"}}], "dependencies": [{{"from": "先执行的intent_type", "to": "后执行的intent_type", "type": "DATA_FLOW/LOGICAL/NONE", "reason": "原因"}}], "switch_type": null}}

单意图时 intents 只有一个元素，dependencies 为空数组。
无法匹配任何意图时输出 GENERAL_ADVICE。
直接输出JSON，不要输出其他内容。

用户输入：{user_input}
```
