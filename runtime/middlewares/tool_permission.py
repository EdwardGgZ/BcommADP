# -*- coding: utf-8 -*-
"""工具权限件：按 yml 配置对工具做「白/黑名单」与「逐工具用户/机构」两类判定。

本件只依赖 ``ctx.user_id``（= GUWP ``userCode``）、GUWP 归属部门与静态参数，
判定依据在 yml 里完全可见。

判定顺序（先命中先返回）：

0. 该 ``tool_call`` 已被用户在 HITL 卡片上确认过（pending 状态 ``executing``）
   → 直接放行。HITL 续跑会重建 Agent 并**重放同一个 tool_call**，本件的判定
   又是无状态的，不在这里放行就会二次弹卡；而 HITL 侧看到 pending 已是
   ``executing`` 会把这次暂停当"重复事件"忽略，工具便永远不执行，
   表现为「点了允许、卡片消失、一句回答都没有」；
1. ``tool_rules`` 里 ``tools`` 命中当前工具 → 按该条规则判定：
   ``allow_users`` / ``allow_org_keywords`` **任一**满足即放行，都不满足按
   ``on_denied`` 处理；匿名用户必然不满足（无工号、无机构）；
2. 匿名用户（``user_id`` 为空或 ``anonymous``）→ 按 ``anonymous_policy``；
3. 走 ``mode`` 的黑/白名单；
4. 仍不拦 → ``next_handler``，交回内置权限引擎（HITL 规则照常生效）。

规则先于 ``anonymous_policy``：否则把 ``anonymous_policy`` 设为 allow 时，
带规则的工具会变得"无 token 即可调用"，规则形同虚设。

``tool_rules`` 是**逐工具**的判定口子：只有写进 ``tools`` 的工具受约束，其余
工具完全不受影响，这就是"其他工具不干涉"。

``allow_org_keywords`` 需要用户归属部门，取自 GUWP
``queryUserOrgInfoByUserInfo`` 返回的 ``branchName``（一人可挂多个机构，**任一**
命中关键词即算通过）。查询结果按 ``org_cache_ttl`` 秒缓存在**模块级**字典里：
Agent 是请求级的、件实例每轮重建，缓存挂在实例上等于没有缓存。

配置示例（``agent_configs/middlewares.yml``）::

    - use: tool_permission
      params:
        tool_rules:
          # 只有这两个工号能用 lookup_customer，其他人被拒
          - tools: [lookup_customer]
            allow_users: ["7654321", "7654322"]
          # 只有 branchName 含"支行"的人能用 query_train_ticket
          - tools: [query_train_ticket]
            allow_org_keywords: ["支行"]

启用方式（与 trace_log 相同，零改 whl）：

1. ``.env``：``MIDDLEWARE_MODULES=...,middlewares.tool_permission:build``
2. ``agent_configs/middlewares.yml``：``- use: tool_permission``
"""
import fnmatch
import logging
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from agentscope.middleware import MiddlewareBase
from agentscope.permission import PermissionBehavior, PermissionDecision

logger = logging.getLogger("as")

#: 别名：middlewares.yml 的 use 与它对应
MIDDLEWARE_NAME = "tool_permission"

_MODES = ("deny_list", "allow_list")

#: on_denied 可取值 → 返回给 Agent 的决策
_ON_DENIED = {
    "deny": PermissionBehavior.DENY,
    "ask": PermissionBehavior.ASK,
}

#: anonymous_policy 可取值 → 匿名用户的决策（None 表示继续走黑白名单）
_ANON_POLICY = {
    "allow": None,
    "deny": PermissionBehavior.DENY,
    "ask": PermissionBehavior.ASK,
}

#: tool_rules 每条规则允许出现的键
_RULE_KEYS = {"tools", "allow_users", "allow_org_keywords"}

#: on_org_error 可取值：GUWP 查询失败时 deny（保守）或 allow（旁路降级）
_ON_ORG_ERROR = ("deny", "allow")

_DEFAULTS = {
    "mode": "deny_list",
    "deny_tools": (),
    "allow_tools": (),
    "on_denied": "deny",
    "anonymous_policy": "allow",
    "tool_rules": (),
    "org_cache_ttl": 300.0,
    "on_org_error": "deny",
}

#: userCode -> (过期时刻 monotonic, branchName 元组)；模块级 = 跨请求复用
_ORG_CACHE: Dict[str, Tuple[float, Tuple[str, ...]]] = {}
_ORG_CACHE_MAX = 1024


def _matches(patterns: Any, tool_name: str) -> bool:
    """大小写敏感的通配匹配（与 whl 的 ``match_tool`` 语义一致）。"""
    return any(fnmatch.fnmatchcase(tool_name, str(p)) for p in patterns or ())


def _is_anonymous(user_id: Any) -> bool:
    """主消息入口 fail-open，取不到身份时 ``user_id`` 就是 ``anonymous``。"""
    uid = str(user_id or "").strip()
    return not uid or uid.lower() == "anonymous"


def _str_tuple(values: Any) -> Tuple[str, ...]:
    """字符串列表收敛：去空白、丢空串。"""
    return tuple(str(v).strip() for v in values or () if str(v).strip())


def _prune_org_cache(now: float) -> None:
    """清掉过期项；仍超上限就整体清空（缓存只加速，丢了不影响正确性）。"""
    for key in [k for k, v in _ORG_CACHE.items() if v[0] <= now]:
        _ORG_CACHE.pop(key, None)
    if len(_ORG_CACHE) >= _ORG_CACHE_MAX:
        _ORG_CACHE.clear()


def _hitl_available() -> bool:
    """HITL 是否已装配（进程级）。

    确认请求（``RequireUserConfirmEvent``）只有 HITL 桥会消费。桥没装配时
    返回 ``ASK`` 会让本轮停在"等确认"上——用户看不到卡片、也拿不到结果，
    日志里没有任何错误。starter 不硬依赖 hitl 包：取不到一律按未启用处理。
    """
    try:
        from bocomagent.executor.process.stream_outcome import hitl_enabled

        return bool(hitl_enabled())
    except Exception:  # noqa: BLE001 - 包不存在 / 未装配
        return False


def _tool_call_id(input_kwargs: dict) -> str:
    """从 hook 入参里取 ``tool_call.id``（不同小版本键名不同）。"""
    for key in ("tool_call", "tool"):
        obj = input_kwargs.get(key)
        if obj is None:
            continue
        if isinstance(obj, dict):
            return str(obj.get("id") or "")
        return str(getattr(obj, "id", "") or "")
    return ""


async def _is_user_confirmed(tool_call_id: str) -> bool:
    """该 ``tool_call`` 是否已被用户确认、正在执行（pending 状态 ``executing``）。

    HITL 续跑（``POST /sessions/{id}/messages/confirm``）会重建 Agent 并重放
    同一个 ``tool_call``，而本件的判定是无状态的：黑名单命中的工具会被再次
    判成 ``ASK``。续跑时 HITL 看到 pending 已是 ``executing``，把这次暂停当
    "重复事件"忽略（``store.put`` 打 "HITL 忽略重复暂停事件" 后返回），既不下发
    卡片也不回注确认结果 —— Agent 就停在那里，工具从未执行，前端也收不到任何
    正文，表现为点了「允许」之后永久卡住。

    这里按 ``tool_call_id`` 精确匹配 pending 状态：``executing`` 只可能由
    ``confirmed=true`` 的确认迁移而来（拒绝路径不进入该状态），因此可安全放行；
    只放行**这一次**调用，不会把黑名单变成永久白名单。

    存储不可用 / HITL 未装配时一律按"未确认"处理，保持原有的 ``ASK`` 语义。
    """
    if not tool_call_id:
        return False
    try:
        from bocomagent.hitl.store import get_pending_store

        item = await get_pending_store().get(tool_call_id)
    except Exception as exc:  # noqa: BLE001 - 未装配/存储异常不得放行
        logger.debug(
            "[ToolPermission] 查询确认状态失败 id=%s: %s", tool_call_id, exc
        )
        return False
    return str(getattr(item, "status", "") or "") == "executing"


def _mode_name(ctx: Any) -> str:
    """当前 Agent 的权限模式名（``default`` / ``dont_ask`` / ...）。

    ``PermissionContext.mode`` 是枚举，``str(枚举)`` 会得到
    ``"PermissionMode.DONT_ASK"``，所以取 ``.value``。拿不到返回空串。
    """
    mode = getattr(getattr(ctx, "permission_context", None), "mode", None)
    return str(getattr(mode, "value", mode) or "").strip().lower()


class ToolPermissionMiddleware(MiddlewareBase):
    """白/黑名单 + 逐工具用户/机构规则。判定异常一律 fail-closed。

    ``ASK`` 并非无条件成立：确认事件只有 HITL 桥会消费，子 Agent / planner
    这类 ``dont_ask`` 模式也不托管。两种情况下一律降级 ``DENY`` 并留 WARN
    （见 ``_degrade_ask``），避免会话停在"等确认"上永远等不到。
    """

    def __init__(self, params: dict, ctx: Any = None) -> None:
        merged = {**_DEFAULTS, **(params or {})}
        self._mode = str(merged["mode"])
        self._deny_tools: Tuple[str, ...] = _str_tuple(merged["deny_tools"])
        self._allow_tools: Tuple[str, ...] = _str_tuple(merged["allow_tools"])
        self._on_denied = str(merged["on_denied"])
        self._anon_policy = str(merged["anonymous_policy"])
        self._org_cache_ttl = max(0.0, float(merged["org_cache_ttl"]))
        self._on_org_error = str(merged["on_org_error"])
        self._rules: List[Dict[str, Any]] = [
            {
                "tools": _str_tuple(rule.get("tools")),
                "allow_users": _str_tuple(rule.get("allow_users")),
                "allow_org_keywords": _str_tuple(
                    rule.get("allow_org_keywords")
                ),
            }
            for rule in merged["tool_rules"] or ()
        ]
        self._agent_code = str(getattr(ctx, "agent_code", "") or "?")
        self._user_id = getattr(ctx, "user_id", None)
        self._perm_mode = _mode_name(ctx)

    async def on_check_permission(
        self,
        agent: Any,
        input_kwargs: dict,
        next_handler: Callable[..., Any],
    ) -> PermissionDecision:
        tool_name = str(
            getattr(input_kwargs.get("tool_call"), "name", "")
            or getattr(input_kwargs.get("tool"), "name", "")
            or ""
        )
        try:
            blocked = await self._decide(tool_name, _tool_call_id(input_kwargs))
        except Exception as exc:  # noqa: BLE001 - 判定异常不能放行
            logger.error(
                "[ToolPermission] 判定异常，按拒绝处理 agent=%s tool=%s err=%s",
                self._agent_code,
                tool_name or "?",
                exc,
            )
            return self._decision(
                PermissionBehavior.DENY, tool_name, "判定异常"
            )

        if blocked is not None:
            return blocked
        # 未命中任何规则：交回内置引擎，HITL 策略与全局规则继续生效
        return await next_handler(**input_kwargs)

    async def _decide(
        self, tool_name: str, tool_call_id: str = ""
    ) -> Optional[PermissionDecision]:
        # 已确认的调用先放行：续跑重放同一个 tool_call 时不能二次弹卡
        if await _is_user_confirmed(tool_call_id):
            logger.info(
                "[ToolPermission] 用户已确认，放行本次调用 agent=%s tool=%s id=%s",
                self._agent_code,
                tool_name or "?",
                tool_call_id,
            )
            return None

        # 规则先于 anonymous_policy：带规则的工具不允许"无身份绕过"
        rule = self._match_rule(tool_name)
        if rule is not None:
            return await self._decide_by_rule(rule, tool_name)

        if _is_anonymous(self._user_id):
            anon = _ANON_POLICY[self._anon_policy]
            if anon is not None:
                return self._decision(anon, tool_name, "匿名用户")

        if self._mode == "allow_list":
            if not _matches(self._allow_tools, tool_name):
                return self._decision(
                    _ON_DENIED[self._on_denied], tool_name, "不在白名单"
                )
            return None

        if _matches(self._deny_tools, tool_name):
            return self._decision(
                _ON_DENIED[self._on_denied], tool_name, "命中黑名单"
            )
        return None

    def _match_rule(self, tool_name: str) -> Optional[Dict[str, Any]]:
        """第一条 ``tools`` 命中的规则；都没有则返回 None（不干涉）。"""
        for rule in self._rules:
            if _matches(rule["tools"], tool_name):
                return rule
        return None

    async def _decide_by_rule(
        self, rule: Dict[str, Any], tool_name: str
    ) -> Optional[PermissionDecision]:
        user_code = str(self._user_id or "").strip()

        # 匿名用户没有工号与机构，任何"仅特定身份可用"的规则都不该通过
        if _is_anonymous(self._user_id):
            return self._decision(
                _ON_DENIED[self._on_denied], tool_name, "匿名用户"
            )

        # 条件之间是「或」：任一满足即放行
        if rule["allow_users"] and user_code in rule["allow_users"]:
            return None

        keywords = rule["allow_org_keywords"]
        if not keywords:
            return self._decision(
                _ON_DENIED[self._on_denied],
                tool_name,
                "当前用户没有该工具的权限",
            )

        try:
            branch_names = await self._branch_names(user_code)
        except Exception as exc:  # noqa: BLE001 - GUWP 属旁路，按配置降级
            if self._on_org_error == "allow":
                logger.error(
                    "[ToolPermission] 机构查询失败，on_org_error=allow 放行 "
                    "agent=%s user=%s tool=%s err=%s",
                    self._agent_code,
                    user_code or "anonymous",
                    tool_name or "?",
                    exc,
                )
                return None
            logger.error(
                "[ToolPermission] 机构查询失败，on_org_error=deny 拒绝 "
                "agent=%s user=%s tool=%s err=%s",
                self._agent_code,
                user_code or "anonymous",
                tool_name or "?",
                exc,
            )
            return self._decision(
                _ON_DENIED[self._on_denied], tool_name, "机构归属查询失败"
            )

        hit = next(
            (
                name
                for name in branch_names
                if any(kw in name for kw in keywords)
            ),
            None,
        )
        if hit is not None:
            logger.info(
                "[ToolPermission] 机构命中放行 agent=%s user=%s tool=%s "
                "branchName=%s",
                self._agent_code,
                user_code,
                tool_name or "?",
                hit,
            )
            return None

        return self._decision(
            _ON_DENIED[self._on_denied],
            tool_name,
            f"当前用户所在机构没有该工具的权限",
        )

    async def _branch_names(self, user_code: str) -> Tuple[str, ...]:
        """取用户归属部门的 ``branchName``（带模块级 TTL 缓存）。"""
        now = time.monotonic()
        cached = _ORG_CACHE.get(user_code)
        if cached is not None and cached[0] > now:
            return cached[1]

        # 延迟导入：guwp 模块缺失时只在真正需要机构判定时暴露失败
        from bocomagent.guwp import GuwpClient

        orgs = await GuwpClient().query_user_org_info_by_user_info(
            user_code=user_code
        )
        names = tuple(
            str(org.get("branchName") or "").strip()
            for org in (orgs or ())
            if isinstance(org, dict)
        )
        names = tuple(n for n in names if n)
        logger.info(
            "[ToolPermission] 查询机构归属 user=%s branchName=%s",
            user_code,
            "/".join(names) or "空",
        )
        if self._org_cache_ttl > 0:
            if len(_ORG_CACHE) >= _ORG_CACHE_MAX:
                _prune_org_cache(now)
            _ORG_CACHE[user_code] = (now + self._org_cache_ttl, names)
        return names

    def _degrade_ask(
        self,
        behavior: PermissionBehavior,
        tool_name: str,
        reason: str,
    ) -> Tuple[PermissionBehavior, str]:
        """``ASK`` 只有在"有人能确认"时才成立，否则降级 ``DENY``。

        三道前提里件只能判断前两道（第三道"调用方是否用 begin_run 包裹"
        由框架保证）：

        1. HITL 已装配——否则 ``RequireUserConfirmEvent`` 无人消费；
        2. 当前 Agent 不是 ``dont_ask``——子 Agent / planner / router 不托管
           确认事件。

        降级成 ``DENY`` 而不是放行：``ask`` 的保守侧就是拒绝；放行等于配置
        写了 ask、实际却 allow，是安全洞。降级必须留 WARN，否则运维只会
        看到"工具被拒"，不知道是环境不支持询问。
        """
        if behavior is not PermissionBehavior.ASK:
            return behavior, reason
        if not _hitl_available():
            why = "HITL 未启用，确认事件无人消费"
        elif self._perm_mode == "dont_ask":
            why = "Agent 权限模式为 dont_ask，确认事件无人托管"
        else:
            return behavior, reason
        logger.warning(
            "[ToolPermission] ASK 无法落地，降级为 DENY agent=%s tool=%s "
            "reason=%s why=%s",
            self._agent_code,
            tool_name or "?",
            reason,
            why,
        )
        return PermissionBehavior.DENY, f"{reason}；{why}"

    def _decision(
        self,
        behavior: PermissionBehavior,
        tool_name: str,
        reason: str,
    ) -> PermissionDecision:
        behavior, reason = self._degrade_ask(behavior, tool_name, reason)
        name = tool_name or "?"
        if behavior is PermissionBehavior.ASK:
            message = f"工具 {name} 需要人工确认（{reason}）"
        else:
            message = f"工具 {name} 已被 tool_permission 拦截（{reason}）"
        logger.info(
            "[ToolPermission] agent=%s user=%s tool=%s behavior=%s reason=%s",
            self._agent_code,
            self._user_id or "anonymous",
            name,
            behavior.value,
            reason,
        )
        return PermissionDecision(
            behavior=behavior,
            message=message,
            decision_reason=f"tool_permission:{reason}",
        )

    async def get_middleware_key(self) -> str:
        return f"tool_permission:{self._agent_code}"


def validate_params(params: dict) -> None:
    """启动期自检：配置写错直接启动失败，不留到请求期才发现全拒或全放。"""
    merged = {**_DEFAULTS, **(params or {})}

    mode = str(merged["mode"])
    if mode not in _MODES:
        raise ValueError(f"params.mode 只接受 {list(_MODES)}，当前为 {mode!r}")

    for key in ("deny_tools", "allow_tools"):
        values = merged[key]
        if isinstance(values, (str, bytes, dict)) or not isinstance(
            values, (list, tuple)
        ):
            raise ValueError(f"params.{key} 必须是字符串列表，当前为 {values!r}")
        for item in values:
            if not str(item).strip():
                raise ValueError(f"params.{key} 含空字符串，通配符会匹配一切")

    on_denied = str(merged["on_denied"])
    if on_denied not in _ON_DENIED:
        raise ValueError(
            f"params.on_denied 只接受 {sorted(_ON_DENIED)}，当前为 {on_denied!r}"
        )

    anon = str(merged["anonymous_policy"])
    if anon not in _ANON_POLICY:
        raise ValueError(
            f"params.anonymous_policy 只接受 {sorted(_ANON_POLICY)}，"
            f"当前为 {anon!r}"
        )

    rules = merged["tool_rules"] or ()
    if isinstance(rules, (str, bytes, dict)) or not isinstance(
        rules, (list, tuple)
    ):
        raise ValueError(
            f"params.tool_rules 必须是映射列表，当前为 {rules!r}"
        )
    for i, rule in enumerate(rules, 1):
        if not isinstance(rule, dict):
            raise ValueError(
                f"params.tool_rules[{i}] 必须是映射，当前为 {rule!r}"
            )
        unknown = set(rule) - _RULE_KEYS
        if unknown:
            raise ValueError(
                f"params.tool_rules[{i}] 含未知键 {sorted(unknown)}，"
                f"可用 {sorted(_RULE_KEYS)}"
            )

        tools = rule.get("tools")
        if (
            isinstance(tools, (str, bytes, dict))
            or not isinstance(tools, (list, tuple))
            or not tools
        ):
            raise ValueError(
                f"params.tool_rules[{i}].tools 必须是非空字符串列表，"
                f"当前为 {tools!r}"
            )
        for name in tools:
            if not str(name).strip():
                raise ValueError(f"params.tool_rules[{i}].tools 含空字符串")

        users = rule.get("allow_users") or ()
        keywords = rule.get("allow_org_keywords") or ()
        for key, values in (
            ("allow_users", users),
            ("allow_org_keywords", keywords),
        ):
            if isinstance(values, (str, bytes, dict)) or not isinstance(
                values, (list, tuple)
            ):
                raise ValueError(
                    f"params.tool_rules[{i}].{key} 必须是字符串列表，"
                    f"当前为 {values!r}"
                )
            for value in values:
                if not str(value).strip():
                    raise ValueError(
                        f"params.tool_rules[{i}].{key} 含空字符串"
                    )

        if not users and not keywords:
            raise ValueError(
                f"params.tool_rules[{i}] 至少要配置 allow_users 或 "
                f"allow_org_keywords 之一，否则该工具对所有身份无条件拒绝"
            )

    ttl = merged["org_cache_ttl"]
    if isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or ttl < 0:
        raise ValueError(
            f"params.org_cache_ttl 必须是非负数（秒），当前为 {ttl!r}"
        )

    on_org_error = str(merged["on_org_error"])
    if on_org_error not in _ON_ORG_ERROR:
        raise ValueError(
            f"params.on_org_error 只接受 {list(_ON_ORG_ERROR)}，"
            f"当前为 {on_org_error!r}"
        )

    # 白名单模式下列表为空 = 所有工具全拒，等同于让 Agent 失去全部工具能力，
    # 这几乎一定是漏配，而不是本意。
    if mode == "allow_list" and not merged["allow_tools"]:
        raise ValueError(
            "params.mode=allow_list 但 allow_tools 为空：这会让所有工具全拒"
        )
    if mode == "deny_list" and not merged["deny_tools"] and not rules:
        logger.warning(
            "[ToolPermission] deny_tools 与 tool_rules 均为空，"
            "本件当前不拦截任何工具（只对匿名用户策略生效）"
        )


def build(ctx: Any, params: dict) -> ToolPermissionMiddleware:
    """工厂：whl 按固定签名调用。"""
    return ToolPermissionMiddleware(params or {}, ctx=ctx)


__all__ = ["MIDDLEWARE_NAME", "ToolPermissionMiddleware", "build", "validate_params"]
