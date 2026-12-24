"""会话入口守卫与目标绑定（平台适配层 ASGI 中间件，不改 SDK whl）。

三类入口由同一中间件处理：

- ``POST /api/sessions``：按请求头 ``X-Adp-Orchestration-Id``（编排会话优先）
  或请求体 ``agentCode`` 把「会话 → 运行目标」绑定写入平台真源
  ``session_targets``；同时在创建前校验调试态智能体不可被外部直接调用。
- ``DELETE /api/sessions/{id}``：会话删除成功后清理目标绑定。
- ``POST /api/sessions/{id}/messages``：校验调试态智能体调用权限，并将编排
  目标写入 ContextVar，供 workspace 适配层把该会话归属到编排目标键，使同一
  编排内所有子智能体共享一个 workspace 与容器。

容器数由 SlotPool 按 owner 配额与单容器会话数上限（``per_user_sessions``，
默认 3，0=不限）分配：同一用户同智能体会话满上限后分配到新的容器，不再在
消息入口做用户级并发限流。全局总上限由保存期预算校验与启动全预热保证。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Awaitable, Callable

from . import session_targets
from .concurrency_target import (
    TARGET_AGENT,
    TARGET_ORCHESTRATION,
    bind_current_orchestration,
    debug_pool_owner,
    normalize_target,
    owner_key,
    reset_current_orchestration,
)
from ..scene_code import (
    bind_current_scene_code,
    reset_current_scene_code,
    resolve_target_scene_code,
)

logger = logging.getLogger("bocomadp.chat_concurrency_guard")

Scope = dict
Message = dict
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

SESSION_CREATE_RE = re.compile(r"/api/sessions/?$")
SESSION_ACTION_RE = re.compile(r"/api/sessions/([^/]+)/action/?$")
CHAT_PATH_RE = re.compile(r"/api/sessions/([^/]+)/messages/?$")
ORCHESTRATION_HEADER = "x-adp-orchestration-id"
SESSION_LOCK_KEY = "bocom:chat:session_lock:{session_id}"

DEFAULT_LEASE_SECONDS = 600.0
DEFAULT_REFRESH_INTERVAL = 180.0
DEFAULT_RELEASE_POLL_INTERVAL = 2.0
DEFAULT_MAX_HOLD_SECONDS = 7200.0

# 单用户对话防刷：并发上限（容器数）由 SlotPool 按 owner 配额承担，
# 全局总上限由保存期预算校验与启动全预热保证；闸机只保留用户维度。
# 0 表示不限，跳过占位。
_ACQUIRE_LUA = """
local now = tonumber(ARGV[1])
local lease = tonumber(ARGV[2])
local member = ARGV[3]
local limit = tonumber(ARGV[4])
if limit > 0 then
    redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now)
    if redis.call('ZCARD', KEYS[1]) >= limit then
        return 'user'
    end
    redis.call('ZADD', KEYS[1], now + lease, member)
    redis.call('PEXPIRE', KEYS[1], math.max(lease * 1000, 60000))
end
return ''
"""

_REFRESH_LUA = """
local now = tonumber(ARGV[1])
local lease = tonumber(ARGV[2])
local member = ARGV[3]
if redis.call('ZSCORE', KEYS[1], member) then
    redis.call('ZADD', KEYS[1], now + lease, member)
    redis.call('PEXPIRE', KEYS[1], math.max(lease * 1000, 60000))
end
return 1
"""

_RELEASE_LUA = """
redis.call('ZREM', KEYS[1], ARGV[1])
if redis.call('ZCARD', KEYS[1]) == 0 then
    redis.call('DEL', KEYS[1])
end
return 1
"""

REASON_USER = "user"

_MESSAGES = {
    REASON_USER: "您同时进行的对话已达上限，请稍后再试",
}


def _record_throttled(scope: str) -> None:
    """并发被拒信号（达到并发上限）；采集层 fail-open，不影响主流程。"""
    try:
        from ....alerting import signals

        signals.emit_counter(signals.KIND_CONCURRENCY_THROTTLED, scope=scope)
    except Exception:  # noqa: BLE001 - 预警采集永不影响对话
        logger.debug("chat guard: emit throttled signal failed", exc_info=True)


def _record_fail_open(stage: str) -> None:
    """闸机异常导致限流失效放行信号（限流实际失效，必须可被发现）。"""
    try:
        from ....alerting import signals

        signals.emit_counter(
            signals.KIND_CONCURRENCY_FAIL_OPEN, scope=f"global:{stage}"
        )
    except Exception:  # noqa: BLE001
        logger.debug("chat guard: emit fail-open signal failed", exc_info=True)


@dataclass(frozen=True)
class ConcurrencySlot:
    """一次聊天请求的用户级防刷名额。

    容器并发上限由 SlotPool 按 owner 配额承担，这里只限制单用户同时对话数。
    """

    key: str
    limit: int
    member: str


async def resolve_pool_affinity(
    target_type: str, target_code: str, user_id: str
) -> tuple[str, str]:
    """判定会话目标的池归属，返回 ``(pool_class, pool_owner)``。

    编排与已发布智能体走业务池；未发布智能体走用户级固定调试池。
    发布状态在此判定一次并落会话绑定，workspace 侧直接读取，避免热路径
    重复查询市场状态。查询异常按业务池兜底，不改变既有行为。
    """
    if target_type == TARGET_ORCHESTRATION:
        return (
            session_targets.POOL_CLASS_BUSINESS,
            owner_key(TARGET_ORCHESTRATION, target_code),
        )
    try:
        from . import concurrency_config

        approved = await concurrency_config.is_agent_approved(target_code)
    except Exception:  # noqa: BLE001 - 判定失败按业务池兜底
        logger.warning(
            "chat guard: pool affinity check failed (agent=%s)",
            target_code, exc_info=True,
        )
        approved = True
    if approved:
        return session_targets.POOL_CLASS_BUSINESS, target_code
    return session_targets.POOL_CLASS_DEBUG, debug_pool_owner(user_id)


class ChatConcurrencyGuard:
    """单用户对话防刷名额的 Redis 租约实现。

    容器并发上限由 SlotPool 按 owner 配额承担，全局总上限由保存期预算校验
    与启动全预热保证；本闸机只防止单个用户同时开过多对话。
    """

    def __init__(
        self,
        *,
        redis_provider: Callable[[], Awaitable[Any | None]] | None = None,
        limit_provider: Callable[[], Awaitable[int]] | None = None,
        lease_seconds: float = DEFAULT_LEASE_SECONDS,
        refresh_interval: float = DEFAULT_REFRESH_INTERVAL,
    ) -> None:
        self._redis_provider = redis_provider
        self._limit_provider = limit_provider
        self._lease_seconds = lease_seconds
        self._refresh_interval = refresh_interval

    async def _redis(self) -> Any | None:
        if self._redis_provider is not None:
            return await self._redis_provider()
        from . import concurrency_config

        return await concurrency_config.redis_client()

    async def _user_limit(self) -> int:
        if self._limit_provider is not None:
            return await self._limit_provider()
        from . import concurrency_config

        try:
            limits = await concurrency_config.runtime_global_limits()
            return limits[concurrency_config.FIELD_PER_USER_SESSIONS]
        except Exception:  # noqa: BLE001 - 热层/配置异常回退 0（不限）
            logger.warning(
                "chat guard: read per-user limit failed, fail-open",
                exc_info=True,
            )
            _record_fail_open("read_limit")
            return 0

    async def resolve(self, user_id: str, member: str) -> ConcurrencySlot:
        return ConcurrencySlot(
            key=user_running_key(user_id),
            limit=await self._user_limit(),
            member=member,
        )

    async def acquire(self, slot: ConcurrencySlot) -> str | None:
        """原子占位；返回 'user' 表示超限，None 表示放行（异常 fail-open）。"""
        client = await self._redis()
        if client is None:
            # Redis 不可用 = 限流实际失效，必须留信号（否则静默放行无人知晓）。
            _record_fail_open("redis_unavailable")
            return None
        try:
            result = await client.eval(
                _ACQUIRE_LUA,
                1,
                slot.key,
                time.time(),
                self._lease_seconds,
                slot.member,
                slot.limit,
            )
            if result is None or result == "" or result == 0:
                return None
            return str(result)
        except Exception:  # noqa: BLE001 - 闸机异常 fail-open
            logger.warning(
                "chat guard: acquire failed, fail-open", exc_info=True
            )
            _record_fail_open("acquire")
            return None

    async def refresh(self, slot: ConcurrencySlot) -> None:
        client = await self._redis()
        if client is None:
            return
        try:
            await client.eval(
                _REFRESH_LUA,
                1,
                slot.key,
                time.time(),
                self._lease_seconds,
                slot.member,
            )
        except Exception:  # noqa: BLE001
            logger.debug("chat guard: refresh failed", exc_info=True)

    async def release(self, slot: ConcurrencySlot) -> None:
        client = await self._redis()
        if client is None:
            return
        try:
            await client.eval(
                _RELEASE_LUA,
                1,
                slot.key,
                slot.member,
            )
        except Exception:  # noqa: BLE001
            logger.warning("chat guard: release failed", exc_info=True)

    async def run_active(self, session_id: str) -> bool:
        """观察 SDK 会话锁是否仍在：用于 redis 流模式判断后台 run 结束。"""
        client = await self._redis()
        if client is None:
            return False
        try:
            exists = await client.exists(
                SESSION_LOCK_KEY.format(session_id=session_id)
            )
            return bool(exists)
        except Exception:  # noqa: BLE001 - 无法观察即保守释放
            return False

    async def hold_lease_loop(self, slot: ConcurrencySlot) -> None:
        """请求/响应期间周期续租，直到被取消。"""
        while True:
            await asyncio.sleep(self._refresh_interval)
            await self.refresh(slot)

    async def watch_run_and_release(
        self,
        *,
        session_id: str,
        slot: ConcurrencySlot,
        poll_interval: float = DEFAULT_RELEASE_POLL_INTERVAL,
        max_hold_seconds: float = DEFAULT_MAX_HOLD_SECONDS,
    ) -> None:
        """redis 流模式：观察会话锁结束（或超时）后释放名额并续租。"""
        deadline = time.monotonic() + max_hold_seconds
        try:
            while time.monotonic() < deadline:
                await asyncio.sleep(poll_interval)
                await self.refresh(slot)
                if not await self.run_active(session_id):
                    return
            logger.warning(
                "chat guard: run release watch timed out (session=%s)",
                session_id,
            )
        finally:
            await self.release(slot)


def _header(scope: Scope, name: str) -> str:
    target = name.lower().encode("utf-8")
    for raw_name, raw_value in scope.get("headers", []):
        if raw_name.lower() == target:
            return raw_value.decode("utf-8", "replace").strip()
    return ""


def _parse_json(raw: bytes) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def extract_target(
    body: dict[str, Any], scope: Scope
) -> tuple[str, str] | None:
    """从请求体与请求头提取显式目标（不考虑会话绑定）。"""
    agent = str(body.get("agent") or "").strip()
    if agent:
        return TARGET_AGENT, agent
    orchestration = body.get("orchestration")
    if not isinstance(orchestration, dict):
        return None
    raw_id = _header(scope, ORCHESTRATION_HEADER)
    if not raw_id:
        return None
    try:
        return normalize_target(TARGET_ORCHESTRATION, raw_id)
    except ValueError:
        return None


async def _scope_operator(scope: Scope) -> str:
    """从可信主体解析操作人：guwpToken 主体优先，?User= 为管理直连入口。

    入口守卫位于 SDK AuthMiddleware 外层，此时 request.state.user 尚未写入；
    因此这里直接用 SDK 同一套 GUWP 校验解析 token 头，再回退 ?User=。
    """
    from fastapi import HTTPException
    from starlette.requests import Request

    from ....products.identity import require_authenticated

    for header_name in ("guwp-token", "guwptoken"):
        token = _header(scope, header_name)
        if not token:
            continue
        try:
            from bocomagent.gateway.auth_middleware import _authenticate_guwp

            principal = await _authenticate_guwp(token)
        except Exception:  # noqa: BLE001 - token 无效/异常时回退直连入口
            principal = None
        user_id = str(getattr(principal, "user_id", "") or "").strip()
        if user_id:
            return user_id
        break
    try:
        return require_authenticated(Request(scope))
    except HTTPException:
        return ""


async def _allow_debug_access(scope: Scope, agent_code: str) -> bool:
    """调试态智能体访问校验（未发布 / 开发态与正式版本不一致）。

    无可信身份（无 guwpToken / ?User=）一律拒绝，避免调试窗口中的未发布
    智能体被外部直接调用。平台内置工作台助手未发布到市场，但属于平台统一
    能力，任意已登录用户可在调试窗口使用；普通草稿智能体仅 owner 或审核员/
    管理员可访问。
    """
    from ....config import SdkAdapterSettings
    from ....ids import is_builtin_agent
    from ....products.identity import is_reviewer
    from ....products.ownership import agent_owner
    from ....sdk.manage_client import ManageClient
    from ....services.agent_service import AgentService

    operator = await _scope_operator(scope)
    if not operator:
        return False
    if is_builtin_agent(agent_code):
        return True
    try:
        if await is_reviewer(operator):
            return True
        agent = await AgentService(
            ManageClient(SdkAdapterSettings.from_env())
        ).get_agent(agent_code)
        return agent_owner(agent) == operator
    except Exception:  # noqa: BLE001
        logger.warning(
            "chat guard: debug access check failed (agent=%s)",
            agent_code,
            exc_info=True,
        )
        return False


def _debug_forbidden_body() -> bytes:
    return json.dumps(
        {
            "detail": "该智能体处于调试态或尚未发布，仅智能体所有者与审核员可在调试窗口调用",
        },
        ensure_ascii=False,
    ).encode("utf-8")


async def _require_callable_target(
    scope: Scope, target_type: str, target_code: str
) -> bool:
    """已发布目标可直接调用；其余智能体（含内置助手）按调试态校验身份。"""
    if target_type != TARGET_AGENT:
        return True
    from ....products.market import is_agent_published

    try:
        if await is_agent_published(target_code):
            return True
    except Exception:  # noqa: BLE001 - 查询异常按不可调用处理
        logger.warning(
            "chat guard: publish state lookup failed (agent=%s)",
            target_code,
            exc_info=True,
        )
    return await _allow_debug_access(scope, target_code)


async def _send_json(send: Send, body: bytes, status: int = 200) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send(
        {"type": "http.response.body", "body": body, "more_body": False}
    )


async def _consume_body(receive: Receive) -> bytes:
    parts: list[bytes] = []
    while True:
        message = await receive()
        if message["type"] == "http.request":
            parts.append(message.get("body", b""))
            if not message.get("more_body", False):
                break
        elif message["type"] == "http.disconnect":
            break
    return b"".join(parts)


def _replay_receive(body: bytes, original: Receive) -> Receive:
    """重放已读取的请求体，后续消息继续委托原始 receive。

    不能合成 http.disconnect：Starlette 的 StreamingResponse 会并发监听
    断开事件，合成 disconnect 会让 SSE 流在首个事件后立刻被取消。
    """
    replayed = False

    async def receive() -> Message:
        nonlocal replayed
        if not replayed:
            replayed = True
            return {
                "type": "http.request",
                "body": body,
                "more_body": False,
            }
        return await original()

    return receive


async def _forward_capture_json(
    app: ASGIApp, scope: Scope, receive: Receive, send: Send
) -> tuple[int, bytes]:
    """透传响应并旁路缓存 JSON 响应体（用于读取新建会话 id）。"""
    status = 200
    content_type = ""
    buffer = False
    parts: list[bytes] = []

    async def send_wrapper(message: Message) -> None:
        nonlocal status, content_type, buffer
        if message["type"] == "http.response.start":
            status = int(message.get("status", 200))
            headers = dict(message.get("headers", []))
            content_type = headers.get(b"content-type", b"").decode(
                "latin-1", "replace"
            )
            buffer = content_type.startswith("application/json")
        elif message["type"] == "http.response.body" and buffer:
            parts.append(message.get("body", b""))
        await send(message)

    await app(scope, receive, send_wrapper)
    return status, b"".join(parts) if buffer else b""


class ChatConcurrencyGuardMiddleware:
    """ASGI 入口守卫：会话目标绑定、编排上下文与调试态外部调用隔离。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(
        self, scope: Scope, receive: Receive, send: Send
    ) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        method = scope.get("method")
        path = scope.get("path", "") or ""
        if method == "POST" and SESSION_CREATE_RE.search(path):
            await self._handle_session_create(scope, receive, send)
            return
        if method == "POST":
            action_match = SESSION_ACTION_RE.search(path)
            if action_match:
                await self._handle_session_action(
                    scope, receive, send, action_match.group(1)
                )
                return
            match = CHAT_PATH_RE.search(path)
            if match:
                await self._handle_chat(
                    scope, receive, send, match.group(1)
                )
                return
        await self.app(scope, receive, send)

    async def _handle_session_create(
        self, scope: Scope, receive: Receive, send: Send
    ) -> None:
        raw = await _consume_body(receive)
        replay = _replay_receive(raw, receive)
        body = _parse_json(raw)
        agent_code = str(
            body.get("agentCode") or body.get("agent_code") or ""
        ).strip()
        raw_orch = _header(scope, ORCHESTRATION_HEADER)
        target: tuple[str, str] | None = None
        if raw_orch:
            try:
                target = normalize_target(
                    TARGET_ORCHESTRATION, raw_orch
                )
            except ValueError:
                logger.warning(
                    "chat guard: invalid orchestration target %r on "
                    "session create",
                    raw_orch,
                )
        elif agent_code:
            try:
                target = normalize_target(TARGET_AGENT, agent_code)
            except ValueError:
                target = None

        if target is None:
            await self.app(scope, replay, send)
            return
        if not await _require_callable_target(scope, target[0], target[1]):
            await _send_json(send, _debug_forbidden_body(), status=403)
            return
        status, response_body = await _forward_capture_json(
            self.app, scope, replay, send
        )
        if not (200 <= status < 300):
            return
        payload = _parse_json(response_body)
        session_id = str(
            payload.get("id") or payload.get("session_id") or ""
        ).strip()
        if not session_id:
            return
        user_id = _header(scope, "x-user-id")
        try:
            pool_class, pool_owner = await resolve_pool_affinity(
                target[0], target[1], user_id
            )
            await session_targets.bind_session_target(
                user_id=user_id,
                session_id=session_id,
                target_type=target[0],
                target_code=target[1],
                pool_class=pool_class,
                pool_owner=pool_owner,
            )
        except Exception:  # noqa: BLE001 - 绑定失败不影响会话创建
            logger.warning(
                "chat guard: bind session target failed (session=%s)",
                session_id,
                exc_info=True,
            )

    async def _handle_session_action(
        self, scope: Scope, receive: Receive, send: Send, session_id: str
    ) -> None:
        raw = await _consume_body(receive)
        replay = _replay_receive(raw, receive)
        body = _parse_json(raw)
        if body.get("action") != "delete":
            await self.app(scope, replay, send)
            return
        status = 200

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message.get("status", 200))
            await send(message)

        await self.app(scope, replay, send_wrapper)
        if 200 <= status < 300:
            await session_targets.clear_session_target(session_id)
            # 槽位复用模式：会话归还（stage-out + 清空槽位会话子树）。
            # 开关关闭或未初始化时 no-op，失败只告警不影响删除主流程。
            try:
                from ..session_slot.session_slot_workspace import release_session_slot

                release_session_slot(session_id)
            except Exception:  # noqa: BLE001
                logger.warning(
                    "chat guard: slot release failed (session=%s)",
                    session_id,
                    exc_info=True,
                )

    async def _resolve_chat_target(
        self, scope: Scope, session_id: str, body: dict[str, Any]
    ) -> tuple[str, str] | None:
        orchestration = body.get("orchestration")
        is_orch_body = isinstance(orchestration, dict)
        raw_orch = (
            _header(scope, ORCHESTRATION_HEADER) if is_orch_body else ""
        )
        if raw_orch:
            try:
                target = normalize_target(
                    TARGET_ORCHESTRATION, raw_orch
                )
                bound = await session_targets.resolve_session_target(
                    session_id
                )
                if bound != target:
                    await self._bind_session(
                        scope, session_id, target[0], target[1]
                    )
                return target
            except ValueError:
                logger.warning(
                    "chat guard: invalid orchestration target %r",
                    raw_orch,
                )
        agent = str(body.get("agent") or "").strip()
        if is_orch_body or not agent:
            bound = await session_targets.resolve_session_target(
                session_id
            )
            if bound is not None:
                return bound
        if agent:
            try:
                return normalize_target(TARGET_AGENT, agent)
            except ValueError:
                return None
        return None

    async def _bind_session(
        self,
        scope: Scope,
        session_id: str,
        target_type: str,
        target_code: str,
    ) -> None:
        try:
            pool_class, pool_owner = await resolve_pool_affinity(
                target_type, target_code, _header(scope, "x-user-id")
            )
            await session_targets.bind_session_target(
                user_id=_header(scope, "x-user-id"),
                session_id=session_id,
                target_type=target_type,
                target_code=target_code,
                pool_class=pool_class,
                pool_owner=pool_owner,
            )
        except Exception:  # noqa: BLE001
            logger.warning(
                "chat guard: bind session target failed (session=%s)",
                session_id,
                exc_info=True,
            )

    async def _handle_chat(
        self, scope: Scope, receive: Receive, send: Send, session_id: str
    ) -> None:
        cached_body = await _consume_body(receive)
        replay = _replay_receive(cached_body, receive)
        body = _parse_json(cached_body)

        target = await self._resolve_chat_target(
            scope, session_id, body
        )
        if target is None:
            if isinstance(body.get("orchestration"), dict):
                logger.warning(
                    "chat guard: orchestration request has no bound "
                    "orchestration target (session=%s)",
                    session_id,
                )
            await self.app(scope, replay, send)
            return

        target_type, target_code = target
        if not await _require_callable_target(scope, target_type, target_code):
            await _send_json(send, _debug_forbidden_body(), status=403)
            return
        token = None
        if target_type == TARGET_ORCHESTRATION:
            token = bind_current_orchestration(target_code)
        scene_token = None
        try:
            reason = await self.guard.acquire(slot)
            if reason is not None:
                logger.warning(
                    "chat throttled: reason=%s target=%s/%s session=%s user=%s",
                    reason,
                    target_type,
                    target_code,
                    session_id,
                    _header(scope, "x-user-id") or "-",
                )
                _record_throttled(
                    f"user:{_header(scope, 'x-user-id') or 'anonymous'}"
                )
                await _send_json(send, _throttled_body(reason))
                return

            held = True
            refresh_task = asyncio.create_task(
                self.guard.hold_lease_loop(slot)
            )
            scene_code = await resolve_target_scene_code(
                target_type, target_code
            )
            if scene_code:
                scene_token = bind_current_scene_code(scene_code)
            await self.app(scope, replay, send)
        finally:
            if scene_token is not None:
                reset_current_scene_code(scene_token)
            if token is not None:
                reset_current_orchestration(token)


def install_chat_concurrency_guard(app: Any) -> None:
    """把入口并发闸机挂到宿主 ASGI 应用（外层，不改 SDK whl）。"""
    if getattr(app.state, "chat_concurrency_guard_installed", False):
        return
    app.add_middleware(ChatConcurrencyGuardMiddleware)
    app.state.chat_concurrency_guard_installed = True


__all__ = [
    "ChatConcurrencyGuardMiddleware",
    "extract_target",
    "install_chat_concurrency_guard",
]
