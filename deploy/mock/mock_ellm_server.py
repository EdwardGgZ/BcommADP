# -*- coding: utf-8 -*-
"""Mock 行内大模型平台（E-LLM）— 可直接运行

位置：仓库根 `mock/` 目录，供所有模块共用（intent-demo、bocom-starter、主服务联调）。

设计：对外协议**完全按行内（E-LLM）平台**，对内调用真实模型（默认 DeepSeek）后
再包装回行内格式。

  1) 取密钥：POST /createSceneApiKey.do
     真实平台用 **multipart/form-data** 提交（curl --form）：
       REQ_MESSAGE={"REQ_HEAD":{"TRANS_PROCESS":"","TRAN_ID":""},
                    "REQ_BODY":{"param":{"sceneCode":"P2025179"}}}
     本 mock 同时兼容 multipart / urlencoded / json 三种提交方式，并按真实报文返回：
       {"RSP_HEAD": {"TRAN_SUCCESS": "1", "TRACE_NO": ..., "TRACE_ID": ...,
                     "PROCESS_STATUS_CODE": "N", "BIZ_TRACE_NO": null},
        "RSP_BODY": {"result": {"apiKey": "...", "timeToLive": 1793242030947, ...},
                     "param": null, "TRAN_ID": "", "TRANS_PROCESS": ""}}
     ``timeToLive`` 是「绝对毫秒时间戳」（与真实平台一致），调用方按量级自动识别。

  2) 模型调用：POST /v1/chat/completions（OpenAI 兼容，即行内格式）
     - 对外：接收行内请求（Bearer 用 createSceneApiKey 下发的 key），返回行内同款
       chat.completion（``model`` 保持调用方请求的模型名，如 DeepSeek-V4-Flash）；
     - 对内：把请求改写为真实 DeepSeek 调用（默认 model=deepseek-flash、
       Authorization=真实 DeepSeek key），拿到上游结果后包装回行内格式。
     - 支持 ``stream: true`` 的 SSE，逐帧把 ``model`` 改回行内模型名。
     - 复刻 401：``sk-invalid-*`` 或已过期 key → 401 invalid_api_key。

这样 bocom-agentscope / bocom-starter 只把地址指向本服务，就能在不接触真实
平台的前提下跑通「动态换证 + 模型调用」全链路：

    DASHSCOPE_BASE_URL=http://127.0.0.1:9200/v1
    ELLM_BASE_URL=http://127.0.0.1:9200/v1
    ELLM_API_KEY_URL=http://127.0.0.1:9200/createSceneApiKey.do
    ELLM_SCENE_CODE=P2024146
    ELLM_DYNAMIC_KEY_ENABLED=true

用法：
    python mock/mock_ellm_server.py                       # 默认走 https://api.deepseek.com
    python mock/mock_ellm_server.py --port 9300
    python mock/mock_ellm_server.py --upstream-model deepseek-chat
    python mock/mock_ellm_server.py --invalid-first 1      # 前 1 次取 key 返回无效 key，演练 401 换证
    python mock/mock_ellm_server.py --always-expired       # 下发的 key 一律「已过期」，演练每次都刷新

``--always-expired``（演练「每次调用前 key 都过期」）：
    每次 createSceneApiKey.do 下发一把**新的** key，且 ``timeToLive`` 返回
    「已到期」（剩余 TTL = 0），调用方（EllmKeyRefresher）本地判定必然过期，
    于是每次模型调用前都会真的去取一次新 key；同时上一次下发的 key 立即
    作废，若调用方没刷新而继续用旧 key，会收到 401 invalid_api_key —— 正好
    覆盖「惰性刷新」和「401 强刷」两条链路。

环境变量（命令行参数优先）：
    MOCK_ELLM_HOST / MOCK_ELLM_PORT / MOCK_ELLM_KEY
    MOCK_ELLM_UPSTREAM / MOCK_ELLM_UPSTREAM_KEY / MOCK_ELLM_UPSTREAM_MODEL
    MOCK_ELLM_TTL_MS / MOCK_ELLM_INVALID_FIRST / MOCK_ELLM_TIMEOUT
    MOCK_ELLM_ALWAYS_EXPIRED（1/true/yes/on 开启）

安全提示：内部真实模型 key 不内置在源码中，必须通过 `--upstream-key` 或
MOCK_ELLM_UPSTREAM_KEY 注入，不要提交真实 key。

依赖：fastapi、uvicorn、httpx（后端 requirements 已包含）
"""

import argparse
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, Optional
from urllib.parse import parse_qs

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.datastructures import UploadFile

# 行内平台下发给调用方的 mock api-key（可通过 --key / MOCK_ELLM_KEY 覆盖）
DEFAULT_KEY = "sk-8059312575e94fe1b701a18112e5a373"
# internal：真实模型端点与凭证（对外不可见；凭证不内置，由环境/参数注入）
DEFAULT_UPSTREAM = "https://api.deepseek.com"
DEFAULT_UPSTREAM_KEY = ""
DEFAULT_UPSTREAM_MODEL = "deepseek-flash"
DEFAULT_TTL_MS = 1_500_000  # 25 分钟
DEFAULT_PORT = 9200
# 调用方未带 model 时，对外展示的行内模型名
DEFAULT_CLIENT_MODEL = "DeepSeek-V4-Flash"

logging.basicConfig(
    level=os.getenv("MOCK_ELLM_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s | %(message)s",
)
logger = logging.getLogger("mock-ellm")


class Config:
    """运行时配置，main() 里由命令行/环境变量填充。"""

    key: str = DEFAULT_KEY                 # 对外下发的行内 key
    upstream: str = DEFAULT_UPSTREAM        # 内部真实模型 base
    upstream_key: str = DEFAULT_UPSTREAM_KEY
    upstream_model: str = DEFAULT_UPSTREAM_MODEL
    ttl_ms: int = DEFAULT_TTL_MS
    invalid_first: int = 0
    # 演练「每次调用都过期」：下发的 key 恒为已到期状态，逼调用方每次都刷新
    always_expired: bool = False
    timeout: float = 300.0
    port_info: str = "0.0.0.0:9200"


cfg = Config()

# 轻量统计：/healthz 可以直接看到 mock 被调用了多少次
_stats: Dict[str, Any] = {
    "key_requests": 0,       # createSceneApiKey.do 被调用次数
    "invalid_served": 0,     # 其中返回了无效 key 的次数
    "proxy_requests": 0,     # 模型调用次数
    "scene_codes": [],       # 最近 5 个 scene_code
    "last_key_at": None,     # 最近一次发 key 的时间
    "last_issued_key": None,  # 最近一次下发的 key（always_expired 模式下逐次替换）
}

# 已下发 key 的到期时间（epoch 秒）：本地复刻「无效/过期 key → 401」，
# 便于演练自动换证；未登记过的 key（如 .env 里的静态 DASHSCOPE_API_KEY）保持宽容放行。
_issued_keys: Dict[str, float] = {}
# always_expired 模式下的 key 序号：每下发一次换一把新 key，便于日志区分与并发排查
_key_seq: int = 0

_client: Optional[httpx.AsyncClient] = None


# ──────────────────────────────────────────────────────────────
# 工具函数
# ──────────────────────────────────────────────────────────────
def _mask(key: str) -> str:
    """日志/健康检查里只露首尾，避免把 key 写进日志文件。"""
    if not key:
        return ""
    if len(key) <= 12:
        return key[:3] + "***"
    return f"{key[:6]}***{key[-4:]}"


def _env_flag(name: str, default: bool = False) -> bool:
    """把 ``MOCK_ELLM_ALWAYS_EXPIRED=1/true/yes/on`` 之类的环境变量解析成布尔。"""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _invalid_key_response() -> JSONResponse:
    """与真实 E-LLM 平台一致的无效 key 报错（401 invalid_api_key）。"""
    return JSONResponse(
        {
            "error": {
                "message": "API KEY不存在或已过期",
                "type": "invalid_request_error",
                "param": None,
                "code": "invalid_api_key",
            }
        },
        status_code=401,
    )


async def _parse_scene_code(request: Request) -> str:
    """从 REQ_MESSAGE 里取 sceneCode。

    兼容真实平台的 multipart/form-data 提交（curl --form），以及调用方实际
    使用的 urlencoded（httpx data=REQ_MESSAGE=...）和 json 三种方式；
    解析不出来也照常返回 key（mock 保持宽容）。
    """
    content_type = (request.headers.get("content-type") or "").lower()
    try:
        if "multipart/form-data" in content_type or "x-www-form-urlencoded" in content_type:
            form = await request.form()
            raw_message: Any = form.get("REQ_MESSAGE", "{}")
            if isinstance(raw_message, UploadFile):
                raw_message = (await raw_message.read()).decode("utf-8", "replace")
            req_message = json.loads(raw_message) if raw_message else {}
        elif "json" in content_type:
            payload = await request.json()
            req_message = payload.get("REQ_MESSAGE", payload)
            if isinstance(req_message, str):
                req_message = json.loads(req_message)
        else:
            raw = await request.body()
            form = parse_qs(raw.decode("utf-8", "replace"))
            req_message = json.loads(form.get("REQ_MESSAGE", ["{}"])[0])
        return ((req_message.get("REQ_BODY") or {}).get("param") or {}).get("sceneCode", "") or ""
    except Exception:  # noqa: BLE001 — mock 不因报文不规范而失败
        return ""


def _build_upstream_url(path: str) -> str:
    """拼内部真实模型地址（DeepSeek 的 OpenAI 兼容根为 https://api.deepseek.com）。"""
    return cfg.upstream.rstrip("/") + "/" + path.lstrip("/")


def _client_model(body: Dict[str, Any]) -> str:
    """对外展示的模型名：沿用调用方请求里的 model（行内模型名）。"""
    model = body.get("model")
    return model if isinstance(model, str) and model else DEFAULT_CLIENT_MODEL


def _translate_thinking(upstream_body: Dict[str, Any]) -> None:
    """把行内/vLLM 风格的思考开关翻译成 DeepSeek 官方 ``thinking`` 参数。

    行内网关协议用 ``chat_template_kwargs.enable_thinking``（EllmChatModel）
    或顶层 ``enable_thinking``（OpenAI 兼容分支）表达“是否思考”，DeepSeek
    官方只认 ``thinking.type``。不翻译时开关被静默忽略，deepseek-flash 默认
    开思考，历史 assistant 消息缺 ``reasoning_content`` 会被上游判 400
    （``reasoning_content must be passed back``）。

    其余 ``chat_template_kwargs`` / ``chat_template`` 是 vLLM 专有字段，上游
    不认，一并剔除，避免把本地推理框架参数透到官方 API。
    """
    flag = upstream_body.pop("enable_thinking", None)
    template_kwargs = upstream_body.pop("chat_template_kwargs", None)
    if isinstance(template_kwargs, dict) and isinstance(
        template_kwargs.get("enable_thinking"), bool
    ):
        flag = template_kwargs["enable_thinking"]
    upstream_body.pop("chat_template", None)
    if isinstance(flag, bool):
        upstream_body["thinking"] = {"type": "enabled" if flag else "disabled"}

    # 关闭思考时上游不产出 reasoning_content：历史消息里残留的非空/空串
    # 都会和“本轮没有思考内容”冲突，统一剔除；开启思考时空串同样非法。
    thinking = upstream_body.get("thinking")
    thinking_off = isinstance(thinking, dict) and thinking.get("type") == "disabled"
    messages = upstream_body.get("messages")
    if isinstance(messages, list):
        for message in messages:
            if not isinstance(message, dict) or message.get("role") != "assistant":
                continue
            if thinking_off or not message.get("reasoning_content"):
                message.pop("reasoning_content", None)


# ──────────────────────────────────────────────────────────────
# 把上游 OpenAI 响应包装成行内（vLLM/DeepSeek-V4-Flash）同款结构
# ──────────────────────────────────────────────────────────────
def _wrap_completion(payload: Dict[str, Any], model: str) -> Dict[str, Any]:
    payload["model"] = model
    payload.setdefault("object", "chat.completion")
    payload.setdefault("service_tier", None)
    payload.setdefault("system_fingerprint", "vllm-0.23.0-tp8-ep-mock")
    payload.setdefault("prompt_logprobs", None)
    payload.setdefault("prompt_token_ids", None)
    payload.setdefault("prompt_text", None)
    payload.setdefault("kv_transfer_params", None)
    for choice in payload.get("choices") or []:
        if not isinstance(choice, dict):
            continue
        choice.setdefault("logprobs", None)
        choice.setdefault("stop_reason", None)
        choice.setdefault("token_ids", None)
        choice.setdefault("routed_experts", None)
        choice.setdefault("finish_reason", None)
        msg = choice.get("message")
        if isinstance(msg, dict):
            msg.setdefault("role", "assistant")
            for key in ("refusal", "annotations", "audio", "function_call", "reasoning"):
                msg.setdefault(key, None)
    return payload


def _wrap_chunk(chunk: Dict[str, Any], model: str) -> Dict[str, Any]:
    chunk["model"] = model
    chunk.setdefault("object", "chat.completion.chunk")
    chunk.setdefault("service_tier", None)
    chunk.setdefault("system_fingerprint", "vllm-0.23.0-tp8-ep-mock")
    for choice in chunk.get("choices") or []:
        if isinstance(choice, dict):
            choice.setdefault("logprobs", None)
            choice.setdefault("stop_reason", None)
            choice.setdefault("token_ids", None)
            choice.setdefault("routed_experts", None)
    return chunk


async def _rewrite_sse(upstream: httpx.Response, model: str) -> AsyncIterator[str]:
    """透传上游 SSE，逐帧把 model 改回行内模型名并补齐行内字段。"""
    try:
        async for line in upstream.aiter_lines():
            if not line:
                continue
            if not line.startswith("data:"):
                yield line + "\n\n"
                continue
            payload = line[len("data:"):].strip()
            if payload == "[DONE]":
                yield "data: [DONE]\n\n"
                continue
            try:
                obj = json.loads(payload)
            except Exception:  # noqa: BLE001
                yield line + "\n\n"
                continue
            if isinstance(obj, dict):
                obj = _wrap_chunk(obj, model)
            yield "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"
    finally:
        await upstream.aclose()


# ──────────────────────────────────────────────────────────────
# 行内 key 校验 + 内部真实模型调用
# ──────────────────────────────────────────────────────────────
def _verify_ellm_key(request: Request) -> Optional[JSONResponse]:
    """校验调用方带来的行内 key；无效/过期返回 401 响应，否则返回 None。"""
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if token.startswith("sk-invalid"):
        logger.warning("拒绝无效 key：%s", _mask(token))
        return _invalid_key_response()
    expires_at = _issued_keys.get(token)
    if expires_at is not None and expires_at < time.time():
        _issued_keys.pop(token, None)
        logger.warning("拒绝过期 key：%s", _mask(token))
        return _invalid_key_response()
    return None


async def _handle_chat(request: Request) -> JSONResponse | StreamingResponse:
    """对外行内格式，对内真实 DeepSeek 调用，再把结果包装回行内格式。"""
    denied = _verify_ellm_key(request)
    if denied is not None:
        return denied

    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        body = {}

    client_model = _client_model(body)
    stream = bool(body.get("stream"))

    # 内部改写：model -> deepseek-flash，Authorization -> 真实 DeepSeek key；
    # 思考开关按 DeepSeek 官方协议翻译（vLLM 字段上游不认）。
    upstream_body = dict(body)
    upstream_body["model"] = cfg.upstream_model
    _translate_thinking(upstream_body)
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg.upstream_key}",
        "Accept": "text/event-stream" if stream else "application/json",
    }
    url = _build_upstream_url("chat/completions")

    if _client is None:  # 理论上 lifespan 之后不会发生
        return JSONResponse({"error": {"message": "not_ready", "type": "api_error"}}, status_code=503)

    _stats["proxy_requests"] += 1
    started = time.perf_counter()
    req = _client.build_request("POST", url, json=upstream_body, headers=headers)
    try:
        resp = await _client.send(req, stream=stream)
    except httpx.HTTPError as exc:
        logger.warning("内部模型请求失败 %s: %s", url, exc)
        return JSONResponse(
            {
                "error": {
                    "message": f"upstream error: {type(exc).__name__}: {exc}",
                    "type": "api_error",
                    "param": None,
                    "code": "upstream_error",
                }
            },
            status_code=502,
        )

    elapsed_ms = (time.perf_counter() - started) * 1000
    logger.info(
        "chat.completions client_model=%s upstream_model=%s stream=%s -> %s (%.0fms)",
        client_model, cfg.upstream_model, stream, resp.status_code, elapsed_ms,
    )

    # 上游错误：原样转成 OpenAI/行内同款错误体返回
    if resp.status_code >= 400:
        raw = await resp.aread()
        await resp.aclose()
        try:
            payload = json.loads(raw)
        except Exception:  # noqa: BLE001
            payload = {
                "error": {
                    "message": raw.decode("utf-8", "replace"),
                    "type": "api_error",
                    "param": None,
                    "code": "upstream_error",
                }
            }
        return JSONResponse(payload, status_code=resp.status_code)

    if stream:
        return StreamingResponse(
            _rewrite_sse(resp, client_model),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    raw = await resp.aread()
    await resp.aclose()
    try:
        payload = json.loads(raw)
    except Exception:  # noqa: BLE001
        return JSONResponse(
            {"error": {"message": "invalid upstream response", "type": "api_error", "code": "upstream_error"}},
            status_code=502,
        )
    return JSONResponse(_wrap_completion(payload, client_model))


# ──────────────────────────────────────────────────────────────
# 应用与生命周期
# ──────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(_: FastAPI):
    global _client
    _client = httpx.AsyncClient(
        timeout=httpx.Timeout(cfg.timeout, connect=10.0),
        follow_redirects=False,
    )
    logger.info(
        "mock-ellm 就绪：listen=%s upstream=%s upstream_model=%s upstream_key=%s "
        "ellm_key=%s ttl_ms=%d invalid_first=%d always_expired=%s",
        cfg.port_info,
        cfg.upstream,
        cfg.upstream_model,
        _mask(cfg.upstream_key),
        _mask(cfg.key),
        cfg.ttl_ms,
        cfg.invalid_first,
        cfg.always_expired,
    )
    if cfg.always_expired:
        logger.warning(
            "always_expired 已开启：每次下发的 key 都判为已过期（TTL=0），"
            "调用方每次模型调用前都会刷新；上一把 key 立即作废（再用即 401）"
        )
    try:
        yield
    finally:
        if _client is not None:
            await _client.aclose()
            _client = None
        logger.info("mock-ellm 已停止")


app = FastAPI(
    title="Mock 行内大模型平台（E-LLM）",
    description="对外行内协议 + 对内真实模型（DeepSeek）调用并包装回行内格式",
    version="1.2.0",
    lifespan=lifespan,
)


# ──────────────────────────────────────────────────────────────
# 1) 取密钥接口（行内报文）
# ──────────────────────────────────────────────────────────────
def _issue_key(scene_code: str) -> Dict[str, Any]:
    global _key_seq

    _stats["key_requests"] += 1
    _stats["last_key_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if scene_code:
        _stats["scene_codes"] = (_stats["scene_codes"] + [scene_code])[-5:]

    now_ms = int(time.time() * 1000)
    # 返回给调用方的 timeToLive（绝对毫秒时间戳）；always_expired 模式下压成「已到期」
    expires_ms = now_ms + cfg.ttl_ms

    # 演练 401：前 N 次故意下发无效 key，逼调用方走「换证 + 重试」
    if _stats["key_requests"] <= cfg.invalid_first:
        _stats["invalid_served"] += 1
        api_key = f"sk-invalid-{_stats['key_requests']}"
        logger.warning(
            "下发无效 key（演练 401）：scene=%s key=%s", scene_code or "-", _mask(api_key)
        )
    elif cfg.always_expired:
        # 演练「每次调用前 key 都已过期」：
        #   1) 每次换一把新 key（旧 key 立刻作废，继续用会 401 → 覆盖 401 强刷链路）；
        #   2) timeToLive 返回「已到期」（剩余 0ms），调用方本地必判过期 →
        #      每次模型调用前都会真的来取一次新 key（覆盖惰性刷新链路）。
        _key_seq += 1
        api_key = f"{cfg.key}-{_key_seq}"
        prev_key = _stats.get("last_issued_key")
        if prev_key and prev_key in _issued_keys:
            _issued_keys[prev_key] = 0.0  # 已过期：再用即 401
        # 刚下发的 key 自身放行，否则「刷新后重试」也会 401，无法走通链路
        _issued_keys[api_key] = float("inf")
        _stats["last_issued_key"] = api_key
        _stats["expired_served"] = _stats.get("expired_served", 0) + 1
        expires_ms = now_ms  # 剩余 TTL = 0 → 调用方判定为已过期
        # 只保留最近若干把 key 的过期标记，避免长时间运行无限增长
        while len(_issued_keys) > 64:
            oldest = next(iter(_issued_keys))
            if oldest == api_key:
                break
            _issued_keys.pop(oldest, None)
        logger.info(
            "下发「已过期」key（演练每次刷新）：scene=%s key=%s",
            scene_code or "-",
            _mask(api_key),
        )
    else:
        api_key = cfg.key
        _issued_keys[api_key] = time.time() + cfg.ttl_ms / 1000
        logger.info("下发 key：scene=%s key=%s", scene_code or "-", _mask(api_key))

    # 真实平台 timeToLive 为「绝对毫秒时间戳」（如 1793242030947），不是 TTL 时长。
    return {
        "RSP_BODY": {
            "result": {
                "apiKey": api_key,
                "timeToLive": expires_ms,
                "systemCode": None,
                "sceneCode": None,
                "sceneAlias": None,
                "userId": None,
                "createTime": None,
                "updateTime": None,
                "userName": None,
                "id": None,
                "validity": None,
            },
            "param": None,
            "TRAN_ID": "",
            "TRANS_PROCESS": "",
        },
        "RSP_HEAD": {
            "TRAN_SUCCESS": "1",
            "TRACE_NO": f"mock-ellm-{now_ms}",
            "TRACE_ID": f"{os.getpid()}.{now_ms}",
            "PROCESS_STATUS_CODE": "N",
            "BIZ_TRACE_NO": None,
        },
    }


@app.post("/createSceneApiKey.do", summary="取动态 api-key")
async def create_scene_api_key(request: Request) -> Dict[str, Any]:
    scene_code = await _parse_scene_code(request)
    return _issue_key(scene_code)


@app.get("/createSceneApiKey.do", summary="取动态 api-key（浏览器自测）")
async def create_scene_api_key_get(sceneCode: str = "") -> Dict[str, Any]:
    """GET 版本只为方便浏览器/curl 自测，服务端实际用 POST。"""
    return _issue_key(sceneCode)


# ──────────────────────────────────────────────────────────────
# 2) 健康检查与首页
# ──────────────────────────────────────────────────────────────
@app.get("/healthz", summary="状态与计数")
async def healthz() -> Dict[str, Any]:
    return {
        "status": "ok",
        "upstream": cfg.upstream,
        "upstream_model": cfg.upstream_model,
        "upstream_key": _mask(cfg.upstream_key),
        "ellm_key": _mask(cfg.key),
        "ttl_ms": cfg.ttl_ms,
        "invalid_first": cfg.invalid_first,
        "always_expired": cfg.always_expired,
        "last_issued_key": _mask(_stats.get("last_issued_key") or ""),
        "stats": {
            "key_requests": _stats["key_requests"],
            "invalid_served": _stats["invalid_served"],
            "expired_served": _stats.get("expired_served", 0),
            "proxy_requests": _stats["proxy_requests"],
            "last_key_at": _stats["last_key_at"],
        },
        "scene_codes": _stats["scene_codes"],
    }


@app.get("/", include_in_schema=False)
async def index() -> Dict[str, Any]:
    return {
        "service": "mock-ellm",
        "desc": "对外行内协议 + 对内真实模型调用并包装回行内格式",
        "upstream": cfg.upstream,
        "upstream_model": cfg.upstream_model,
        "endpoints": {
            "POST /createSceneApiKey.do": "按 ELLM 报文（multipart/urlencoded/json）返回 apiKey / timeToLive",
            "GET  /healthz": "状态、调用计数、最近 scene_code",
            "POST /v1/chat/completions": "行内格式入参/出参；内部调用真实模型",
        },
        "example": {
            "DASHSCOPE_BASE_URL": "http://127.0.0.1:9200/v1",
            "ELLM_API_KEY_URL": "http://127.0.0.1:9200/createSceneApiKey.do",
            "ELLM_BASE_URL": "http://127.0.0.1:9200/v1",
            "ELLM_SCENE_CODE": "P2024146",
            "ELLM_DYNAMIC_KEY_ENABLED": "true",
        },
    }


# ──────────────────────────────────────────────────────────────
# 3) 模型调用（catch-all；仅 /v1/chat/completions 有实现）
# ──────────────────────────────────────────────────────────────
@app.api_route(
    "/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    include_in_schema=False,
)
async def proxy(path: str, request: Request):
    p = path.strip("/")
    if p in ("v1/chat/completions", "chat/completions"):
        return await _handle_chat(request)
    if p in ("v1/models", "models"):
        return JSONResponse(
            {
                "object": "list",
                "data": [
                    {
                        "id": DEFAULT_CLIENT_MODEL,
                        "object": "model",
                        "created": int(time.time()),
                        "owned_by": "bocom-ellm",
                    }
                ],
            }
        )
    return JSONResponse(
        {
            "error": {
                "message": f"mock-ellm: unsupported path /{path}",
                "type": "invalid_request_error",
                "param": None,
                "code": "not_found",
            }
        },
        status_code=404,
    )


# ──────────────────────────────────────────────────────────────
# 启动
# ──────────────────────────────────────────────────────────────
def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Mock 行内大模型平台：对外行内协议 + 对内真实模型调用",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--host", default=os.getenv("MOCK_ELLM_HOST", "0.0.0.0"), help="监听地址")
    parser.add_argument(
        "--port", type=int, default=int(os.getenv("MOCK_ELLM_PORT", DEFAULT_PORT)), help="监听端口"
    )
    parser.add_argument(
        "--key", default=os.getenv("MOCK_ELLM_KEY", DEFAULT_KEY), help="对外下发的行内 api-key"
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("MOCK_ELLM_UPSTREAM", DEFAULT_UPSTREAM),
        help="内部真实模型（OpenAI 兼容）base，如 https://api.deepseek.com",
    )
    parser.add_argument(
        "--upstream-key",
        default=os.getenv("MOCK_ELLM_UPSTREAM_KEY", DEFAULT_UPSTREAM_KEY),
        help="内部真实模型 api-key（不下发给调用方）",
    )
    parser.add_argument(
        "--upstream-model",
        default=os.getenv("MOCK_ELLM_UPSTREAM_MODEL", DEFAULT_UPSTREAM_MODEL),
        help="内部真实模型名（如 deepseek-flash）",
    )
    parser.add_argument(
        "--ttl-ms",
        type=int,
        default=int(os.getenv("MOCK_ELLM_TTL_MS", DEFAULT_TTL_MS)),
        help="对外 key 有效期（毫秒，返回时换算成绝对时间戳）",
    )
    parser.add_argument(
        "--invalid-first",
        type=int,
        default=int(os.getenv("MOCK_ELLM_INVALID_FIRST", 0)),
        help="前 N 次取 key 返回无效 key，用于演练 401 自动换证",
    )
    parser.add_argument(
        "--always-expired",
        action="store_true",
        default=_env_flag("MOCK_ELLM_ALWAYS_EXPIRED", False),
        help=(
            "每次下发的 key 都判为已过期（timeToLive=now，剩余 TTL=0），"
            "演练调用方每次模型调用前都刷新 key；上一把 key 随即作废"
        ),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=float(os.getenv("MOCK_ELLM_TIMEOUT", 300)),
        help="调用内部模型的超时（秒）",
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    if not (args.upstream_key or "").strip():
        raise SystemExit(
            "缺少内部真实模型 api-key：请设置 MOCK_ELLM_UPSTREAM_KEY 或传入 "
            "--upstream-key"
        )
    cfg.key = args.key
    cfg.upstream = (args.base_url or DEFAULT_UPSTREAM).strip()
    cfg.upstream_key = args.upstream_key
    cfg.upstream_model = args.upstream_model
    cfg.ttl_ms = args.ttl_ms
    cfg.invalid_first = args.invalid_first
    cfg.always_expired = args.always_expired
    cfg.timeout = args.timeout
    cfg.port_info = f"{args.host}:{args.port}"

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
