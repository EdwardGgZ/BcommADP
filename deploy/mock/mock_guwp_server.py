# -*- coding: utf-8 -*-
"""GUWP 用户/机构中心 mock 服务（本地联调用，替代真实 GUWP 网关）。

模拟首期开放的三个接口（路径与真实网关一致，仅 base_url 不同）：

- ``POST /1.0/userCenter/user/queryUserByToken`` —— 按 token 查用户，
  token 按接口规范放在**请求体**（裸字符串，非 JSON、非请求头）；
- ``POST /1.0/userCenter/user/queryUserInfo`` —— 按用户标识四选一
  （userId / userCode / loginName / userIdNo）查用户详情；
- ``POST /1.0/userCenter/userOrg/queryUserOrgInfoByUserInfo`` —— 按用户
  标识四选一查归属部门，``data`` 为**数组**（一人可挂多个机构）。

响应信封为简单结构（非 EAGP 的 RSP_HEAD/RSP_BODY）：

    {"success": true, "data": <...>, "errCode": null, "errMsg": null}

启动（在仓库根执行）：
    python bocom-starter/mock/mock_guwp_server.py   # 监听 127.0.0.1:9300

配合服务端使用（base_url 指向本 mock）：
    GUWP_BASE_URL=http://127.0.0.1:9300
    python bocom-starter/main.py

微应用统一入口（本地契约验证，2026-11-13 新增）：
    POST /GUWP.GUWP-USERCENTER.V-1.0/{processId}.{suffix}
    表单字段 REQ_MESSAGE = json({"REQ_HEAD": {"TRAN_PROCESS": ...},
                                 "REQ_BODY": {restApiRequest 信封}})
    严格校验平台契约（restApiRequest 信封存在、requestBody 为字符串、
    TRAN_PROCESS / requestMapping.processId / URL 交易码三者一致），
    违约返回 4xx 并附 detail；通过后复用与直连同一套业务数据，
    响应包 RSP_HEAD/RSP_BODY（业务信封内嵌在 restApiResponse 中）。
    可用 curl 直接向本入口发报文验证契约；客户端侧本地无行内 SDK，默认降级直连。

鉴权约定：三个已启用接口**不携带 ``guwp-token`` 请求头**（token 在
queryUserByToken 的请求体），故本 mock 不做 guwp-token 存在性校验。

校验约定（模拟"多员工库 + 按键查找"，贴近真实接口语义）：
- ``queryUserByToken`` 在数据文件 ``queryUserByToken`` 的 token->用户 映射
  中按键查找，命中返回该用户，否则 ``success=true`` + ``data=null``（查不到
  不算业务失败）；
- ``queryUserInfo`` / ``queryUserOrgInfoByUserInfo`` 在数据文件员工列表中按
  用户标识（userId / userCode / loginName / userIdNo）等值查找，命中返回该
  员工（/其机构数组），否则 ``success=false`` + ``errCode=GUWP00000100041``
  + ``errMsg=用户不存在``。

错误注入（magic 值，用于演练客户端失败语义）：
- ``mock-error``   -> HTTP 200 + ``success=false`` 业务失败；
- ``mock-500``     -> HTTP 500；
- ``mock-badjson`` -> HTTP 200 + 非 JSON 文本；
- ``mock-timeout`` -> 延迟 3 秒后再回包（配合客户端短超时触发超时）。
"""
import asyncio
import json
import os
from urllib.parse import parse_qs

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

DATA_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "guwp.json"
)

TOKEN_PATH = "/1.0/userCenter/user/queryUserByToken"
USER_INFO_PATH = "/1.0/userCenter/user/queryUserInfo"
USER_ORG_PATH = "/1.0/userCenter/userOrg/queryUserOrgInfoByUserInfo"

# 微应用统一入口：{system}.{micro_app}.{version}/{processId}.{suffix}
MICROAPP_ROOT = "/GUWP.GUWP-USERCENTER.V-1.0"
#: 交易码 -> 业务类型（token=裸字符串请求体；user/org=JSON 对象请求体）
_PROCESS_ROUTES = {
    "userCenter_user_queryUserByToken": "token",
    "userCenter_user_queryUserInfo": "user",
    "userCenter_userOrg_queryUserOrgInfoByUserInfo": "org",
}
#: 成功应答的传输层头（真实平台字段：TRAN_SUCCESS/TRACE_NO/...）
_RSP_HEAD_OK = {
    "TRAN_SUCCESS": "1",
    "TRACE_NO": "mock-trace-no",
    "TRACE_ID": "mock-trace-id",
    "PROCESS_STATUS_CODE": "N",
    "BIZ_TRACE_NO": None,
}

app = FastAPI(title="GUWP Mock", docs_url="/mock/docs")

#: 简单统计（供 /healthz 与「零请求」断言读取）
_STATS = {"requests": 0}


# ---------------------------------------------------------------------------
# 对外只读访问器：测试 fixture 只通过这三个公开函数读/清统计，
# 不直接碰 _STATS（Agent.md §4.2.5：跨模块不碰私有成员）。
# ---------------------------------------------------------------------------

def reset_stats() -> None:
    """归零统计（fixture 每次起服务前调用，保证用例计数独立）。"""
    _STATS.clear()
    _STATS["requests"] = 0


def request_count() -> int:
    """累计业务请求数（供「参数不合法时不发请求」类断言）。"""
    return _STATS["requests"]


def last_request() -> dict:
    """最近一次请求的细节（method/url/path/headers/body），无请求时返回空字典。"""
    return dict(_STATS.get("last_request") or {})


def microapp_request_count() -> int:
    """微应用统一入口收到的请求累计数（与直连业务计数分开统计）。"""
    return _STATS.get("microapp_requests", 0)


def microapp_last_request() -> dict:
    """微应用统一入口最近一次请求（path/headers/body=原始表单文本）。"""
    return dict(_STATS.get("microapp_last_request") or {})


def _load_data() -> dict:
    """读取 mock 数据（每次请求重读，便于热改数据）。"""
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _ok(data) -> JSONResponse:
    """成功信封。"""
    return JSONResponse(
        content={"success": True, "data": data, "errCode": None, "errMsg": None}
    )


def _biz_error(err_code: str, err_msg: str) -> JSONResponse:
    """业务失败信封（HTTP 200 + success=false）。"""
    return JSONResponse(
        content={
            "success": False,
            "data": None,
            "errCode": err_code,
            "errMsg": err_msg,
        }
    )


def _capture(request: Request, body: bytes) -> None:
    """记录最近一次请求的细节（URL/路径/头/体），供测试契约断言读取。"""
    _STATS["last_request"] = {
        "method": request.method,
        "url": str(request.url),
        "path": request.url.path,
        "headers": dict(request.headers),
        "body": body.decode("utf-8"),
    }


async def _maybe_magic(hint) -> Response | None:
    """magic 值注入；返回 None 表示无 magic、按正常流程处理。"""
    if hint == "mock-error":
        return _biz_error(
            "BIZ-0001",
            "用户中心服务异常：令牌鉴权未通过（mock 模拟业务失败）",
        )
    if hint == "mock-500":
        return JSONResponse(status_code=500, content={"error": "mock internal error"})
    if hint == "mock-badjson":
        return Response(content="<html>this is not json</html>", media_type="text/html")
    if hint == "mock-timeout":
        await asyncio.sleep(3.0)
        return None
    return None


_IDENTIFIER_FIELDS = ("userId", "userCode", "loginName", "userIdNo")


def _identifier_mismatch(body: dict, record: dict) -> bool:
    """任一已传的用户标识字段与给定记录不一致 -> True。"""
    for field in _IDENTIFIER_FIELDS:
        if field in body and str(body[field]) != str(record.get(field)):
            return True
    return False


def _find_by_identifier(records: list, body: dict):
    """在员工列表中按四选一标识等值查找，命中返回该记录，否则 None。"""
    for record in records:
        if not _identifier_mismatch(body, record):
            return record
    return None


@app.get("/healthz")
async def healthz() -> dict:
    """就绪探测 + 请求计数（供测试 fixture 等待就绪、断言零请求）。"""
    return {"status": "ok", "requests": _STATS["requests"]}


# ---------------------------------------------------------------------------
# 业务体：直连接口与微应用统一入口共用同一套数据与查找逻辑。
# 返回值统一为直连信封 dict（success/data/errCode/errMsg）。
# 注：magic 错误注入仅在直连接口生效（微应用入口不支持）。
# ---------------------------------------------------------------------------

async def _biz_query_user_by_token(token: str) -> dict:
    """按 token->用户 映射按键查找；未命中 success=true + data=null。"""
    records = (await asyncio.to_thread(_load_data))["queryUserByToken"]
    user = records.get(token)
    if user is None:
        return {"success": True, "data": None, "errCode": None, "errMsg": None}
    return {"success": True, "data": user, "errCode": None, "errMsg": None}


async def _biz_query_user_info(body: dict) -> dict:
    """按用户标识四选一查用户详情；未命中业务失败。"""
    users = (await asyncio.to_thread(_load_data))["queryUserInfo"]
    user = _find_by_identifier(users, body)
    if user is None:
        return {
            "success": False,
            "data": None,
            "errCode": "GUWP00000100041",
            "errMsg": "用户不存在",
        }
    return {"success": True, "data": user, "errCode": None, "errMsg": None}


async def _biz_query_user_org(body: dict) -> dict:
    """按用户标识四选一查归属部门（data 为数组）；未命中业务失败。"""
    bundles = (await asyncio.to_thread(_load_data))["queryUserOrgInfoByUserInfo"]
    bundle = _find_by_identifier(bundles, body)
    if bundle is None:
        return {
            "success": False,
            "data": None,
            "errCode": "GUWP00000100041",
            "errMsg": "用户不存在",
        }
    return {"success": True, "data": bundle["orgs"], "errCode": None, "errMsg": None}


@app.post(TOKEN_PATH)
async def query_user_by_token(request: Request) -> Response:
    """按 token 查用户：token 为请求体裸字符串，按 token->用户 映射按键查找。"""
    _STATS["requests"] += 1
    raw_bytes = await request.body()
    _capture(request, raw_bytes)
    token = raw_bytes.decode("utf-8").strip()

    magic = await _maybe_magic(token)
    if magic is not None:
        return magic

    return JSONResponse(await _biz_query_user_by_token(token))


@app.post(USER_INFO_PATH)
async def query_user_info(request: Request) -> Response:
    """按用户标识四选一在员工列表中查用户详情，未命中则业务失败。"""
    _STATS["requests"] += 1
    raw_bytes = await request.body()
    _capture(request, raw_bytes)
    body = json.loads(raw_bytes.decode("utf-8"))
    hint = body.get("loginName") or body.get("userCode") or body.get("userIdNo")

    magic = await _maybe_magic(hint)
    if magic is not None:
        return magic

    return JSONResponse(await _biz_query_user_info(body))


@app.post(USER_ORG_PATH)
async def query_user_org_info_by_user_info(request: Request) -> Response:
    """按用户标识四选一查归属部门（data 为数组），未命中则业务失败。"""
    _STATS["requests"] += 1
    raw_bytes = await request.body()
    _capture(request, raw_bytes)
    body = json.loads(raw_bytes.decode("utf-8"))
    hint = body.get("loginName") or body.get("userCode") or body.get("userIdNo")

    magic = await _maybe_magic(hint)
    if magic is not None:
        return magic

    return JSONResponse(await _biz_query_user_org(body))


# ---------------------------------------------------------------------------
# 微应用统一入口（本地契约验证）：按行内微应用框架的传输契约收发报文。
# 请求：表单 REQ_MESSAGE = json({"REQ_HEAD": {"TRAN_PROCESS": pid},
#                                 "REQ_BODY": {restApiRequest 信封}})
# 响应：{"RSP_HEAD": {...}, "RSP_BODY": {"restApiResponse": 直连信封}}
# 契约依据：GUWP 微应用平台调用示例 schema + file4me/invoker.py 源码。
# ---------------------------------------------------------------------------

def _microapp_response(inner: dict) -> JSONResponse:
    """把直连信封包装成微应用传输信封（RSP_HEAD + restApiResponse）。"""
    return JSONResponse(
        content={"RSP_HEAD": dict(_RSP_HEAD_OK), "RSP_BODY": {"restApiResponse": inner}}
    )


def _reject(status_code: int, detail: str) -> JSONResponse:
    """契约违约：返回 4xx JSON（SDK 拿到的是无 restApiResponse 的 dict，
    客户端按确定性结构异常报错，日志可见，不会静默降级掩盖问题）。"""
    return JSONResponse(status_code=status_code, content={"detail": detail})


@app.post(MICROAPP_ROOT + "/{trans_path:path}")
async def microapp_entry(request: Request, trans_path: str) -> Response:
    """微应用统一入口：解表单 → 校验契约 → 路由到共用业务体 → 包 RSP 信封。

    契约校验（全部通过才执行业务，任何违约返回 4xx）：
    - REQ_MESSAGE 表单字段存在且为 JSON；
    - REQ_BODY 是含 restApiRequest 信封的对象；
    - restVariables.requestBody 是字符串（平台 schema 规定）；
    - URL 交易码 / REQ_HEAD.TRAN_PROCESS / requestMapping.processId 三者一致。
    """
    _STATS["microapp_requests"] = _STATS.get("microapp_requests", 0) + 1
    raw_bytes = await request.body()
    _STATS["microapp_last_request"] = {
        "path": request.url.path,
        "headers": dict(request.headers),
        "body": raw_bytes.decode("utf-8"),
    }

    form = parse_qs(raw_bytes.decode("utf-8"))
    req_message = (form.get("REQ_MESSAGE") or [""])[0]
    if not req_message:
        return _reject(400, "表单缺少 REQ_MESSAGE 字段（微应用框架传输契约）")
    try:
        req = json.loads(req_message)
    except ValueError as e:
        return _reject(400, f"REQ_MESSAGE 非 JSON: {e}")

    if not isinstance(req, dict):
        return _reject(400, "REQ_MESSAGE 顶层必须是对象")
    req_head = req.get("REQ_HEAD") or {}
    req_body = req.get("REQ_BODY")
    process_id = str(req_head.get("TRAN_PROCESS") or "")
    # 去掉 URL 尾缀（.bocms / .do 等）得到交易码
    path_pid = trans_path.rsplit(".", 1)[0] if "." in trans_path else trans_path

    envelope = req_body.get("restApiRequest") if isinstance(req_body, dict) else None
    if not isinstance(envelope, dict):
        return _reject(
            400, "REQ_BODY 缺少 restApiRequest 信封（平台 schema 要求）"
        )
    mapping = envelope.get("requestMapping") or {}
    rest_vars = envelope.get("restVariables") or {}
    request_body = rest_vars.get("requestBody")

    errors = []
    if process_id and path_pid and process_id != path_pid:
        errors.append(
            f"REQ_HEAD.TRAN_PROCESS({process_id}) 与 URL 交易码({path_pid}) 不一致"
        )
    if mapping.get("processId") and mapping["processId"] != path_pid:
        errors.append(
            f"requestMapping.processId({mapping['processId']}) "
            f"与 URL 交易码({path_pid}) 不一致"
        )
    if not isinstance(request_body, str):
        errors.append("restVariables.requestBody 必须是字符串（平台 schema 规定）")
    if errors:
        return _reject(400, "；".join(errors))

    if path_pid not in _PROCESS_ROUTES:
        return _reject(404, f"未知交易码: {path_pid}")

    kind = _PROCESS_ROUTES[path_pid]
    if kind == "token":
        return _microapp_response(await _biz_query_user_by_token(request_body))

    try:
        body = json.loads(request_body)
    except ValueError as e:
        return _reject(400, f"requestBody 非 JSON: {e}")
    if kind == "user":
        return _microapp_response(await _biz_query_user_info(body))
    return _microapp_response(await _biz_query_user_org(body))


if __name__ == "__main__":
    uvicorn.run(app, host=os.getenv("MOCK_GUWP_HOST", "0.0.0.0"), port=int(os.getenv("MOCK_GUWP_PORT", "9300")), log_level="INFO")