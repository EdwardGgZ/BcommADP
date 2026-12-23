"""预警规则：模型校验、内置默认规则与版本化读写。

匹配语义（全局默认 + 智能体例外）：

- 规则**身份** = ``rule_id`` + ``agent_code``（``agent_code`` 为空 = 全局默认）；
- ``scope=global`` 对所有目标生效，新上线智能体自动覆盖，不会漏配；
- ``scope=agent`` **整条替换**同 ``rule_id`` 的全局规则，不做字段级合并
  （"阈值用 agent 的、渠道用全局的"这种半合并最容易出 bug）；
- 例外规则 ``enabled=false`` → 该智能体对该规则显式关闭；
- 全局维度指标（``concurrency_fail_open``）只能 ``scope=global``。

存储：平台仓储 ``alert_rules`` 域单行（``id="platform"``），payload 为
``{"version": N, "rules": [...]}``。每次写入版本 +1，读取不涨；写入必须带
``expected_version``，与库中版本不符即冲突（409），不静默覆盖别人的修改。
读不到 / 解析失败时回落内置默认并尽力写回，不让一份坏配置把预警整体停摆。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from ..products.store import get_product_repository, now_iso
from .config import AlertingSettings
from .metrics import GLOBAL_ONLY_METRICS, METRIC_CATALOG

logger = logging.getLogger("bocomadp.alerting.rules")

DOMAIN = "alert_rules"
SETTINGS_ID = "platform"

VALID_OPS = frozenset({">=", ">", "<=", "<", "=="})
VALID_SEVERITIES = frozenset({"info", "warning", "critical"})
SCOPE_GLOBAL = "global"
SCOPE_AGENT = "agent"
VALID_SCOPES = frozenset({SCOPE_GLOBAL, SCOPE_AGENT})

#: 规则字段白名单（未知字段一律拒绝，避免脏数据进 payload）
RULE_FIELDS = (
    "rule_id",
    "name",
    "scope",
    "agent_code",
    "metric",
    "op",
    "threshold",
    "for_occurrences",
    "severity",
    "cooldown_minutes",
    "enabled",
    "description",
)
#: 身份字段：创建后不可修改
IDENTITY_FIELDS = ("rule_id", "scope", "agent_code", "metric")

_WRITE_LOCK = asyncio.Lock()


class RuleError(ValueError):
    """规则校验失败（映射 422）。"""


class VersionConflict(RuntimeError):
    """期望版本与库中版本不符（映射 409）。"""


class RuleExists(RuntimeError):
    """同身份规则已存在（映射 409）。"""


class RuleNotFound(RuntimeError):
    """规则不存在（映射 404）。"""


def builtin_rules(settings: AlertingSettings | None = None) -> list[dict[str, Any]]:
    """内置默认规则：覆盖本期 3 条预警 + 4 条告警（外加闸机被拒与 fail-open）。"""
    cfg = settings or AlertingSettings.from_env()
    return [
        {
            "rule_id": "concurrency_near_limit",
            "name": "即将达到并发上限",
            "scope": SCOPE_GLOBAL,
            "agent_code": "",
            "metric": "concurrency_utilization",
            "op": ">=",
            "threshold": cfg.concurrency_warn_ratio,
            "for_occurrences": 2,
            "severity": "warning",
            "cooldown_minutes": cfg.cooldown_minutes,
            "enabled": True,
            "description": "并发水位达到上限的预警比例（默认 80%）",
        },
        {
            "rule_id": "concurrency_reached_limit",
            "name": "已达到并发上限",
            "scope": SCOPE_GLOBAL,
            "agent_code": "",
            "metric": "concurrency_utilization",
            "op": ">=",
            "threshold": 1.0,
            "for_occurrences": 1,
            "severity": "critical",
            "cooldown_minutes": cfg.cooldown_minutes,
            "enabled": True,
            "description": "并发水位达到 100%，新会话将被拒绝",
        },
        {
            "rule_id": "concurrency_throttled",
            "name": "并发闸机拒绝请求",
            "scope": SCOPE_GLOBAL,
            "agent_code": "",
            "metric": "concurrency_throttled",
            "op": ">=",
            "threshold": 1,
            "for_occurrences": 1,
            "severity": "critical",
            "cooldown_minutes": cfg.cooldown_minutes,
            "enabled": True,
            "description": "窗口内出现并发超限拒绝（用户已受影响）",
        },
        {
            "rule_id": "concurrency_fail_open",
            "name": "并发闸机限流失效",
            "scope": SCOPE_GLOBAL,
            "agent_code": "",
            "metric": "concurrency_fail_open",
            "op": ">=",
            "threshold": 1,
            "for_occurrences": 1,
            "severity": "critical",
            "cooldown_minutes": cfg.cooldown_minutes,
            "enabled": True,
            "description": "闸机异常导致 fail-open 放行，限流实际失效",
        },
        {
            "rule_id": "loop_near_limit",
            "name": "即将达到最大 loop 次数",
            "scope": SCOPE_GLOBAL,
            "agent_code": "",
            "metric": "loop_utilization",
            "op": ">=",
            "threshold": cfg.loop_warn_ratio,
            "for_occurrences": 1,
            "severity": "warning",
            "cooldown_minutes": cfg.cooldown_minutes,
            "enabled": True,
            "description": "ReAct 循环进度达到最大次数的预警比例（默认 80%）",
        },
        {
            "rule_id": "loop_max_reached",
            "name": "已达到最大 loop 次数",
            "scope": SCOPE_GLOBAL,
            "agent_code": "",
            "metric": "loop_exceeded",
            "op": ">=",
            "threshold": 1,
            "for_occurrences": 1,
            "severity": "critical",
            "cooldown_minutes": cfg.cooldown_minutes,
            "enabled": True,
            "description": "推理-行动循环被最大次数截断，回答可能不完整",
        },
        {
            "rule_id": "first_token_slow",
            "name": "首 token 延迟过高",
            "scope": SCOPE_GLOBAL,
            "agent_code": "",
            "metric": "first_token_latency_ms",
            "op": ">=",
            "threshold": cfg.first_token_warn_ms,
            "for_occurrences": 1,
            "severity": "warning",
            "cooldown_minutes": cfg.cooldown_minutes,
            "enabled": True,
            "description": "首 token 延迟超过阈值（默认 3000ms）",
        },
        {
            "rule_id": "tool_call_failed",
            "name": "工具调用失败",
            "scope": SCOPE_GLOBAL,
            "agent_code": "",
            "metric": "tool_call_failed",
            "op": ">=",
            "threshold": 1,
            "for_occurrences": 1,
            "severity": "critical",
            "cooldown_minutes": cfg.cooldown_minutes,
            "enabled": True,
            "description": "窗口内出现工具调用失败",
        },
        {
            "rule_id": "knowledge_search_failed",
            "name": "知识库检索失败",
            "scope": SCOPE_GLOBAL,
            "agent_code": "",
            "metric": "knowledge_search_failed",
            "op": ">=",
            "threshold": 1,
            "for_occurrences": 1,
            "severity": "critical",
            "cooldown_minutes": cfg.cooldown_minutes,
            "enabled": True,
            "description": "窗口内出现知识库/FAQ/联网检索失败",
        },
    ]


def _identity(rule: dict[str, Any]) -> tuple[str, str]:
    return str(rule.get("rule_id") or ""), str(rule.get("agent_code") or "")


def validate_rule(raw: Any) -> dict[str, Any]:
    """校验并归一化一条规则；未知字段 / 未知指标 / 越界阈值一律拒绝。"""
    if not isinstance(raw, dict):
        raise RuleError("规则必须是对象")
    unknown = sorted(set(raw) - set(RULE_FIELDS))
    if unknown:
        raise RuleError(f"未知字段：{unknown}")

    rule_id = str(raw.get("rule_id") or "").strip()
    if not 1 <= len(rule_id) <= 64:
        raise RuleError("rule_id 长度需在 1~64 之间")
    name = str(raw.get("name") or "").strip() or rule_id

    scope = str(raw.get("scope") or SCOPE_GLOBAL).strip().lower()
    if scope not in VALID_SCOPES:
        raise RuleError(f"scope 只支持 {sorted(VALID_SCOPES)}")
    agent_code = str(raw.get("agent_code") or "").strip()
    if scope == SCOPE_AGENT and not agent_code:
        raise RuleError("scope=agent 时必须提供 agent_code")
    if scope == SCOPE_GLOBAL and agent_code:
        raise RuleError("scope=global 时 agent_code 必须为空")

    metric = str(raw.get("metric") or "").strip()
    if metric not in METRIC_CATALOG:
        raise RuleError(f"未知指标：{metric}（可选：{sorted(METRIC_CATALOG)}）")
    if scope == SCOPE_AGENT and metric in GLOBAL_ONLY_METRICS:
        raise RuleError(f"指标 {metric} 是全局维度，只能 scope=global")

    op = str(raw.get("op") or ">=").strip()
    if op not in VALID_OPS:
        raise RuleError(f"op 只支持 {sorted(VALID_OPS)}")
    try:
        threshold = float(raw.get("threshold"))
    except (TypeError, ValueError) as exc:
        raise RuleError("threshold 必须是数值") from exc
    if threshold < 0:
        raise RuleError("threshold 不能为负数")

    try:
        for_occurrences = int(raw.get("for_occurrences", 1))
    except (TypeError, ValueError) as exc:
        raise RuleError("for_occurrences 必须是整数") from exc
    if not 1 <= for_occurrences <= 20:
        raise RuleError("for_occurrences 需在 1~20 之间")

    severity = str(raw.get("severity") or "warning").strip().lower()
    if severity not in VALID_SEVERITIES:
        raise RuleError(f"severity 只支持 {sorted(VALID_SEVERITIES)}")

    try:
        cooldown = int(raw.get("cooldown_minutes", 10))
    except (TypeError, ValueError) as exc:
        raise RuleError("cooldown_minutes 必须是整数") from exc
    if not 1 <= cooldown <= 1440:
        raise RuleError("cooldown_minutes 需在 1~1440 之间")

    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise RuleError("enabled 必须是布尔值")

    return {
        "rule_id": rule_id,
        "name": name,
        "scope": scope,
        "agent_code": agent_code if scope == SCOPE_AGENT else "",
        "metric": metric,
        "op": op,
        "threshold": threshold,
        "for_occurrences": for_occurrences,
        "severity": severity,
        "cooldown_minutes": cooldown,
        "enabled": enabled,
        "description": str(raw.get("description") or ""),
    }


def validate_rules(raw: Any) -> list[dict[str, Any]]:
    """校验整份规则列表，并拒绝重复身份。"""
    if not isinstance(raw, list):
        raise RuleError("rules 必须是列表")
    rules: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        rule = validate_rule(item)
        identity = _identity(rule)
        if identity in seen:
            raise RuleError(
                f"规则重复：rule_id={identity[0]} agent_code={identity[1] or '-'}"
            )
        seen.add(identity)
        rules.append(rule)
    return rules


def _record_payload(record: dict[str, Any]) -> dict[str, Any]:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}


async def _read() -> dict[str, Any] | None:
    records = await get_product_repository().list(DOMAIN)
    return next((item for item in records if item.get("id") == SETTINGS_ID), None)


async def load_rules_versioned() -> dict[str, Any]:
    """读取规则与版本；读不到 / 非法时回落内置默认并尽力写回。"""
    try:
        record = await _read()
    except Exception:  # noqa: BLE001 - DB 不可用按无配置处理
        logger.warning("alerting rules: read failed, use builtin", exc_info=True)
        return {"version": 0, "rules": builtin_rules(), "source": "builtin"}
    if record is None:
        return await _seed()
    payload = _record_payload(record)
    try:
        version = int(payload.get("version", 0))
    except (TypeError, ValueError):
        version = 0
    try:
        rules = validate_rules(payload.get("rules"))
    except RuleError:
        logger.warning("alerting rules: stored rules invalid, fallback builtin")
        return await _seed()
    if not rules:
        return await _seed()
    return {"version": version, "rules": rules, "source": "store"}


async def _seed() -> dict[str, Any]:
    rules = builtin_rules()
    try:
        saved = await _write(rules, expected_version=None)
    except Exception:  # noqa: BLE001 - 播种失败只告警，评估器仍用内置规则
        logger.warning("alerting rules: seed failed", exc_info=True)
        return {"version": 0, "rules": rules, "source": "builtin"}
    return {**saved, "source": "seeded"}


async def _write(
    rules: list[dict[str, Any]], *, expected_version: int | None
) -> dict[str, Any]:
    """写规则并版本 +1；``expected_version`` 不符抛 :class:`VersionConflict`。"""
    repository = get_product_repository()
    async with _WRITE_LOCK:
        record = await _read()
        current_version = 0
        if record is not None:
            try:
                current_version = int(_record_payload(record).get("version", 0))
            except (TypeError, ValueError):
                current_version = 0
        if expected_version is not None and current_version != expected_version:
            raise VersionConflict(
                f"规则版本冲突：期望 {expected_version}，当前 {current_version}"
            )
        new_version = current_version + 1
        payload = {"version": new_version, "rules": rules}
        if record is None:
            await repository.insert(
                DOMAIN,
                {
                    "id": SETTINGS_ID,
                    "user_id": "platform",
                    "payload": payload,
                    "created_at": now_iso(),
                    "updated_at": now_iso(),
                },
            )
        else:
            await repository.update(
                DOMAIN,
                record["id"],
                {"payload": payload, "updated_at": now_iso()},
            )
        return {"version": new_version, "rules": rules}


async def save_rules(
    rules: Any, *, expected_version: int | None
) -> dict[str, Any]:
    """整份覆盖（必须带 ``expected_version``）。"""
    validated = validate_rules(rules)
    return await _write(validated, expected_version=expected_version)


async def reset_rules(*, expected_version: int | None) -> dict[str, Any]:
    """恢复内置默认规则。"""
    return await _write(builtin_rules(), expected_version=expected_version)


async def create_rule(raw: Any, *, expected_version: int | None) -> dict[str, Any]:
    current = await load_rules_versioned()
    rule = validate_rule(raw)
    identity = _identity(rule)
    if any(_identity(item) == identity for item in current["rules"]):
        raise RuleExists(
            f"规则已存在：rule_id={identity[0]} agent_code={identity[1] or '-'}"
        )
    rules = [*current["rules"], rule]
    saved = await _write(
        rules, expected_version=expected_version if expected_version is not None
        else current["version"]
    )
    return {**saved, "rule": rule}


async def patch_rule(
    rule_id: str,
    changes: Any,
    *,
    agent_code: str = "",
    expected_version: int | None,
) -> dict[str, Any]:
    """部分更新；身份字段不可改，改完重新过一遍模型校验。"""
    if not isinstance(changes, dict):
        raise RuleError("请求体必须是对象")
    illegal = sorted(set(changes) & set(IDENTITY_FIELDS))
    if illegal:
        raise RuleError(f"身份字段不可修改：{illegal}")
    current = await load_rules_versioned()
    identity = (str(rule_id or "").strip(), str(agent_code or "").strip())
    rules = list(current["rules"])
    index = next(
        (i for i, item in enumerate(rules) if _identity(item) == identity), None
    )
    if index is None:
        raise RuleNotFound(
            f"规则不存在：rule_id={identity[0]} agent_code={identity[1] or '-'}"
        )
    merged = {**rules[index], **changes}
    rules[index] = validate_rule(merged)
    saved = await _write(
        rules,
        expected_version=expected_version if expected_version is not None
        else current["version"],
    )
    return {**saved, "rule": rules[index]}


async def delete_rule(
    rule_id: str, *, agent_code: str = "", expected_version: int | None
) -> dict[str, Any]:
    current = await load_rules_versioned()
    identity = (str(rule_id or "").strip(), str(agent_code or "").strip())
    rules = [
        item for item in current["rules"] if _identity(item) != identity
    ]
    if len(rules) == len(current["rules"]):
        raise RuleNotFound(
            f"规则不存在：rule_id={identity[0]} agent_code={identity[1] or '-'}"
        )
    return await _write(
        rules,
        expected_version=expected_version if expected_version is not None
        else current["version"],
    )


def select_rule(
    rules: list[dict[str, Any]], rule_id: str, agent_code: str
) -> dict[str, Any] | None:
    """按目标解析生效规则：智能体例外整条替换全局默认。"""
    code = str(agent_code or "").strip()
    for rule in rules:
        if rule.get("rule_id") == rule_id and rule.get("scope") == SCOPE_AGENT:
            if str(rule.get("agent_code") or "") == code:
                return rule
    for rule in rules:
        if rule.get("rule_id") == rule_id and rule.get("scope") == SCOPE_GLOBAL:
            return rule
    return None


def evaluate_condition(rule: dict[str, Any], value: float | None) -> bool | None:
    """判断是否命中；``value`` 为 None（数据不可用）返回 None。"""
    if value is None:
        return None
    op = rule.get("op")
    threshold = float(rule.get("threshold", 0.0))
    if op == ">=":
        return value >= threshold
    if op == ">":
        return value > threshold
    if op == "<=":
        return value <= threshold
    if op == "<":
        return value < threshold
    if op == "==":
        return value == threshold
    return None


__all__ = [
    "DOMAIN",
    "IDENTITY_FIELDS",
    "RULE_FIELDS",
    "RuleError",
    "RuleExists",
    "RuleNotFound",
    "VersionConflict",
    "builtin_rules",
    "create_rule",
    "delete_rule",
    "evaluate_condition",
    "load_rules_versioned",
    "patch_rule",
    "reset_rules",
    "save_rules",
    "select_rule",
    "validate_rule",
    "validate_rules",
]
