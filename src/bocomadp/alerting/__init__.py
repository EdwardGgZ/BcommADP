"""平台预警告警能力。

分层（每层只做一件事，任何故障都不影响对话）：

- :mod:`.config`    部署参数（``ADP_ALERT_*``）
- :mod:`.settings`  运行期可调参数（统计窗口 ``window_minutes`` 持久化）
- :mod:`.agents`    告警目标智能体解析（agent_code / agent_name）
- :mod:`.signals`   采集：只发信号（Redis 分钟桶 + 进程内降级），不判断
- :mod:`.metrics`   指标：水位采样 + 窗口聚合，产出「指标 × 目标」当前值
- :mod:`.rules`     规则：模型校验 + 内置默认 + 全局/例外匹配 + 版本化读写
- :mod:`.store`     状态：活跃 / 历史 / 恢复
- :mod:`.notifier`  通知：webhook + 字段白名单
- :mod:`.evaluator` 评估：周期任务 + 触发/恢复 + 试跑

指标与阈值口径见 :mod:`.metrics`；规则匹配语义见 :mod:`.rules`。
"""

from .config import AlertingSettings
from .evaluator import AlertEvaluator, get_evaluator, reset_evaluator
from .metrics import METRIC_CATALOG, collect
from .rules import builtin_rules, load_rules_versioned

__all__ = [
    "AlertEvaluator",
    "AlertingSettings",
    "METRIC_CATALOG",
    "builtin_rules",
    "collect",
    "get_evaluator",
    "load_rules_versioned",
    "reset_evaluator",
]
