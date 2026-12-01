# -*- coding: utf-8 -*-
"""EUVD 记忆平台 mock 服务（本地联调用，替代真实 uat2 网关）。

模拟记忆 SDK（``euvd_memory_pysdk``）在 uat2 环境请求的四个端点，**路径与
真实网关一致，仅 base_url 不同**（SDK 环境表 uat2 = http://12.244.167.46，
路径表见 ``euvd_memory_pysdk/register.py`` 的 ``DEFAULT_ENDPOINTS``）：

- ``POST /EUVD.EUVD-MEMORIES.V-1.0/searchMemory.do``           —— 检索记忆；
- ``POST /EUVD.EUVD-MEMORIES.V-1.0/saveMemoriesStandard.do``   —— 标准录入；
- ``POST /EUVD.EUVD-MEMORIES.V-1.0/queryPortrait.do``          —— 查用户画像；
- ``POST /EUVD.EUVD-MEMORIES.V-1.0/registerAgent.do``          —— 注册智能体。

报文约定（与 SDK 端一致，勿改）：

- 请求：``application/x-www-form-urlencoded``，单字段 ``REQ_MESSAGE=<JSON>``，
  JSON = ``{"REQ_HEAD":{"TRAN_PROCESS":...},"REQ_BODY":{"param":{...}}}``，
  字段为小驼峰；
- 响应：JSON 对象 ``{"RSP_HEAD":{...},"RSP_BODY":{"result":...}}``，
  ``TRAN_SUCCESS`` 必须是**字符串** ``"1"`` —— SDK 用等值比较
  （``JumpStandardResponse.check_http_success``），给布尔/数字一律判失败。

``result`` 形状（SDK 与平台门面已固化，mock 不能自创）：

- searchMemory.do → **数组**，元素至少含 ``memory``（记忆中间件只取该字段）；
- saveMemoriesStandard.do → **裸字符串 "success"**（平台门面按此判定，给
  对象会走三次重试后抛错）；
- queryPortrait.do → ``{"total":int,"portraits":[{portraitContent,userCode,portraitType}]}``；
- registerAgent.do → ``{"agentId","agentName","agentPlat","caller"}``，
  ``caller`` 缺失会被门面判失败（真实平台返回的调用方标识）。

启动（默认 127.0.0.1:9400，与手册端口表 9090/8080/9300/9280/8000/5178 不冲突）：
    python bocom-starter/mock/mock_memory_server.py
    python bocom-starter/mock/mock_memory_server.py --host 0.0.0.0 --port 9400

配合后端使用（base_url 只能经环境变量注入：``MemorySettings`` 不含
base_url 字段，``MemoriesClientConfig.from_env`` 优先读
``EUVD_MEMORIES_<ENV>_BASE_URL``，其次 ``EUVD_MEMORIES_BASE_URL``）：
    EUVD_MEMORIES_UAT2_BASE_URL=http://127.0.0.1:9400
    python bocom-starter/main.py

校验约定（贴近平台语义的宽松模拟，不轻易报业务失败）：

- 保存按 ``(userCode, agentId)`` 归档在进程内存（重启即清空，便于
  "保存 → 检索"闭环验证）；
- 检索先返回本进程已保存的记忆（score 0.96 起），再回落到
  ``data/memory.json`` 的种子记忆（关键字命中 +0.05），按 topK 截断；
- 身份字段缺失时按空串归档，不做强校验（真实平台是否有强校验未知，
  mock 不替它拒绝）。

错误注入（magic 值，用于演练客户端失败语义；命中任意字符串入参即生效）：
- ``mock-error``   → HTTP 200 + ``TRAN_SUCCESS="0"``（SDK success=False）；
- ``mock-500``     → HTTP 500（SDK 抛 MemoriesServerError）；
- ``mock-badjson`` → HTTP 200 + 非 JSON 文本（SDK 抛 MemoriesApiError）；
- ``mock-timeout`` → 延迟 3 秒再回包（SDK 读超时默认 10s，需调大才触发）。
"""
import argparse
import asyncio
import hashlib
import json
import os
import uuid
from datetime import datetime
from typing import Any, Optional

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

#: 服务路径前缀（与真实 uat2 网关照抄）。
SERVICE_PREFIX = "/EUVD.EUVD-MEMORIES.V-1.0"
SEARCH_PATH = f"{SERVICE_PREFIX}/searchMemory.do"
SAVE_PATH = f"{SERVICE_PREFIX}/saveMemoriesStandard.do"
PORTRAIT_PATH = f"{SERVICE_PREFIX}/queryPortrait.do"
REGISTER_PATH = f"{SERVICE_PREFIX}/registerAgent.do"

DATA_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "memory.json"
)

#: 检索未传 topK 时的默认条数（与平台侧默认量级一致）。
DEFAULT_TOP_K = 5
#: 种子记忆的时间戳固定值：同一条种子多次检索返回稳定，便于反复比对。
_SEED_TIME = "2026-01-01 00:00:00"
#: 错误注入的 magic 值。
_MAGIC_VALUES = ("mock-error", "mock-500", "mock-badjson", "mock-timeout")

app = FastAPI(title="EUVD Memory Mock", docs_url="/mock/docs")

#: 进程内状态：注册的 agent 与已保存的记忆（重启即清空）。
_AGENTS: dict[str, dict] = {}
_MEMORIES: dict[tuple[str, str], list[dict]] = {}

#: 轻量统计（供 /healthz 与测试断言读取）。
_STATS: dict[str, Any] = {"requests": 0, "by_process": {}, "last_request": {}}


# ---------------------------------------------------------------------------
# 对外只读访问器：测试 fixture 只通过这几个公开函数读/清统计，
# 不直接碰 _STATS / _AGENTS / _MEMORIES（Agent.md §4.2.5：跨模块不碰私有成员）。
# ---------------------------------------------------------------------------

def reset_stats() -> None:
    """归零统计与进程内状态（fixture 每次起服务前调用，保证用例互不影响）。"""
    _STATS.clear()
    _STATS.update({"requests": 0, "by_process": {}, "last_request": {}})
    _AGENTS.clear()
    _MEMORIES.clear()


def request_count() -> int:
    """累计业务请求数（供「参数不合法时不发请求」类断言）。"""
    return _STATS["requests"]


def last_request() -> dict:
    """最近一次请求的细节（method/url/path/headers/body），无请求时返回空字典。"""
    return dict(_STATS.get("last_request") or {})


# ---------------------------------------------------------------------------
# 数据与信封
# ---------------------------------------------------------------------------

def _load_data() -> dict:
    """读取 mock 数据（每次请求重读，便于热改种子记忆/画像）。"""
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _rsp_head(success: str) -> dict:
    """EAGP 风格响应头；TRAN_SUCCESS 只能是字符串 "1"/"0"。"""
    return {
        "TRAN_SUCCESS": success,
        "TRACE_NO": "MOCK-TRACE",
        "TRACE_ID": f"MOCK-{uuid.uuid4().hex[:12]}",
        "PROCESS_STATUS_CODE": "Y" if success == "1" else "E",
        "BIZ_TRACE_NO": None,
    }


def _ok(result: Any) -> JSONResponse:
    """成功信封：result 原样放进 RSP_BODY.result。"""
    return JSONResponse(content={"RSP_HEAD": _rsp_head("1"), "RSP_BODY": {"result": result}})


def _fail(message: str) -> JSONResponse:
    """业务失败信封（HTTP 200 + TRAN_SUCCESS=0，SDK 转成 success=False）。"""
    return JSONResponse(
        content={
            "RSP_HEAD": _error_message(message),
            "RSP_BODY": {"result": None},
        }
    )


def _error_message(message: str) -> dict:
    """失败响应头：ERROR_MESSAGE 是 SDK 取错误文案的唯一来源。"""
    head = _rsp_head("0")
    head["ERROR_MESSAGE"] = message
    return head


def _capture(request: Request, body: bytes) -> None:
    """记录最近一次请求的细节（URL/路径/头/体），供契约断言读取。"""
    _STATS["last_request"] = {
        "method": request.method,
        "url": str(request.url),
        "path": request.url.path,
        "headers": dict(request.headers),
        "body": body.decode("utf-8", "replace"),
    }


def _parse_envelope(raw: bytes, form: Any) -> dict:
    """从表单字段 REQ_MESSAGE 取 JSON 信封；缺字段时容忍裸 JSON 请求体。"""
    message = None
    try:
        message = form.get("REQ_MESSAGE") if form is not None else None
    except Exception:  # noqa: BLE001 — 表单解析异常按报文不规范处理
        message = None
    if not message:
        try:
            return json.loads(raw.decode("utf-8", "replace") or "{}")
        except (TypeError, ValueError):
            return {}
    try:
        return json.loads(message)
    except (TypeError, ValueError):
        return {}


def _pick_magic(param: dict) -> str:
    """在入参里找 magic 值（任一字符串字段命中即生效）。"""
    for value in param.values():
        if isinstance(value, str) and value in _MAGIC_VALUES:
            return value
    return ""


async def _maybe_magic(hint: str) -> Optional[Response]:
    """magic 值注入；返回 None 表示无 magic、按正常流程处理。"""
    if hint == "mock-error":
        return _fail("记忆平台服务异常（mock 模拟业务失败）")
    if hint == "mock-500":
        return JSONResponse(status_code=500, content={"error": "mock internal error"})
    if hint == "mock-badjson":
        return Response(content="<html>this is not json</html>", media_type="text/html")
    if hint == "mock-timeout":
        await asyncio.sleep(3.0)
        return None
    return None


# ---------------------------------------------------------------------------
# 记忆条目构造
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _item(
    memory: str,
    user_code: str,
    agent_id: str,
    score: float,
    metadata: Optional[dict] = None,
    when: str = "",
) -> dict:
    """构造检索条目：字段名与平台 Java 侧小驼峰一致（SDK 负责转蛇形）。"""
    stamp = when or _now()
    return {
        "id": _digest(f"{user_code}|{agent_id}|{memory}"),
        "memory": memory,
        "score": round(score, 4),
        "createdAt": stamp,
        "updatedAt": stamp,
        "userId": user_code,
        "agentId": agent_id,
        "scoreDetails": {"source": "mock"},
        "metadata": dict(metadata or {}),
        "hash": _digest(memory),
    }


def _fold_messages(messages: Any) -> str:
    """把 messages 折叠成一条记忆正文：取末两条被发送的 ``role:content``。"""
    parts = []
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        content = str(message.get("content") or "").strip()
        if content:
            parts.append(f"{message.get('role') or ''}:{content}")
    return "；".join(parts[-2:])


# ---------------------------------------------------------------------------
# 四个接口的业务处理
# ---------------------------------------------------------------------------

def _search(param: dict) -> Response:
    """检索记忆：进程内已存记忆优先，再回落种子记忆，按 topK 截断。"""
    user_code = str(param.get("userCode") or "")
    agent_id = str(param.get("agentId") or "")
    keyword = str(param.get("keyword") or "").strip()
    try:
        top_k = int(param.get("topK")) if param.get("topK") is not None else DEFAULT_TOP_K
    except (TypeError, ValueError):
        top_k = DEFAULT_TOP_K

    candidates = [dict(item) for item in _MEMORIES.get((user_code, agent_id), [])]
    for seed in _load_data().get("memories", []):
        candidates.append(
            _item(
                str(seed.get("memory") or ""),
                user_code,
                agent_id,
                float(seed.get("score") or 0.8),
                {"source": "seed"},
                _SEED_TIME,
            )
        )

    for item in candidates:
        if keyword and keyword in item["memory"]:
            item["score"] = round(min(0.99, item["score"] + 0.05), 4)

    candidates.sort(key=lambda item: item["score"], reverse=True)
    return _ok(candidates[:top_k] if top_k > 0 else [])


def _save(param: dict) -> Response:
    """标准录入：messages 折叠成一条记忆归档，result 为裸串 "success"。"""
    user_code = str(param.get("userCode") or param.get("loginName") or "")
    agent_id = str(param.get("agentId") or "")
    memory = _fold_messages(param.get("messages"))
    if not memory:
        return _fail("messages 为空：mock 折叠不出记忆正文")

    metadata = {
        "runId": param.get("runId"),
        "dataSource": param.get("dataSource"),
        "memoryType": param.get("memoryType"),
        "infer": param.get("infer"),
    }
    _MEMORIES.setdefault((user_code, agent_id), []).append(
        _item(memory, user_code, agent_id, 0.96, metadata)
    )
    return _ok("success")


def _portrait(param: dict) -> Response:
    """查用户画像：种子画像按请求 userId 回填（mock 不区分用户）。"""
    user_code = str(param.get("userCode") or "")
    portraits = [
        {
            "portraitContent": str(item.get("portraitContent") or ""),
            "userCode": user_code,
            "portraitType": int(item.get("portraitType") or 1),
        }
        for item in _load_data().get("portraits", [])
    ]
    return _ok({"total": len(portraits), "portraits": portraits})


def _register(param: dict) -> Response:
    """注册智能体：回填 caller（门面缺它会判失败），重复注册幂等覆盖。"""
    agent_id = str(param.get("agentId") or "")
    record = {
        "agentId": agent_id,
        "agentName": str(param.get("agentName") or ""),
        "agentPlat": int(param.get("agentPlat") or 0),
        "caller": f"mock-caller-{agent_id}",
    }
    _AGENTS[agent_id] = record
    return _ok(dict(record))


_HANDLERS = {
    "search_memory": _search,
    "save_memories_standard": _save,
    "query_portrait": _portrait,
    "register_agent": _register,
}


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------

async def _handle(request: Request, process: str) -> Response:
    """统一入口：解析信封 → 校验 TRAN_PROCESS → 错误注入 → 分发业务处理。"""
    _STATS["requests"] += 1
    _STATS["by_process"][process] = _STATS["by_process"].get(process, 0) + 1
    raw = await request.body()
    _capture(request, raw)

    envelope = _parse_envelope(raw, await request.form())
    head = envelope.get("REQ_HEAD") or {}
    actual = str(head.get("TRAN_PROCESS") or "")
    if actual and actual != process:
        return _fail(f"TRAN_PROCESS 与路径不匹配：{actual} != {process}")

    param = (envelope.get("REQ_BODY") or {}).get("param") or {}
    magic = await _maybe_magic(_pick_magic(param))
    if magic is not None:
        return magic

    return _HANDLERS[process](param)


@app.post(SEARCH_PATH)
async def search_memory(request: Request) -> Response:
    """POST /EUVD.EUVD-MEMORIES.V-1.0/searchMemory.do"""
    return await _handle(request, "search_memory")


@app.post(SAVE_PATH)
async def save_memories_standard(request: Request) -> Response:
    """POST /EUVD.EUVD-MEMORIES.V-1.0/saveMemoriesStandard.do"""
    return await _handle(request, "save_memories_standard")


@app.post(PORTRAIT_PATH)
async def query_portrait(request: Request) -> Response:
    """POST /EUVD.EUVD-MEMORIES.V-1.0/queryPortrait.do"""
    return await _handle(request, "query_portrait")


@app.post(REGISTER_PATH)
async def register_agent(request: Request) -> Response:
    """POST /EUVD.EUVD-MEMORIES.V-1.0/registerAgent.do"""
    return await _handle(request, "register_agent")


@app.get("/healthz")
async def healthz() -> dict:
    """就绪探测 + 调用计数（供等待就绪、断言零请求）。"""
    return {
        "status": "ok",
        "requests": _STATS["requests"],
        "by_process": dict(_STATS["by_process"]),
        "agents": len(_AGENTS),
        "memories": sum(len(items) for items in _MEMORIES.values()),
    }


@app.get("/", include_in_schema=False)
async def index() -> dict:
    return {
        "service": "mock-memory",
        "desc": "EUVD 记忆平台 mock（uat2 四接口）",
        "endpoints": {
            f"POST {SEARCH_PATH}": "检索记忆，result 为数组",
            f"POST {SAVE_PATH}": '标准录入，result 为裸串 "success"',
            f"POST {PORTRAIT_PATH}": "用户画像，result 含 total/portraits",
            f"POST {REGISTER_PATH}": "注册智能体，result 含 caller",
            "GET  /healthz": "状态与调用计数",
        },
        "example": {"EUVD_MEMORIES_UAT2_BASE_URL": "http://127.0.0.1:9400"},
    }


# ---------------------------------------------------------------------------
# 启动
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="EUVD 记忆平台 mock：uat2 的四个 .do 接口",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--host", default=os.getenv("MOCK_MEMORY_HOST", "127.0.0.1"), help="监听地址")
    parser.add_argument(
        "--port", type=int, default=int(os.getenv("MOCK_MEMORY_PORT", 9400)), help="监听端口"
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    uvicorn.run(app, host=args.host, port=args.port, log_level="INFO")


if __name__ == "__main__":
    main()
