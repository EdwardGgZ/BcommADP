# -*- coding: utf-8 -*-
"""交心技能市场 mock 服务（本地联调用，替代真实 EAGP 网关）。

模拟两个端点（路径与真实网关一致，仅 base_url 不同）：

- ``POST /EAGP.EAGP-AGENT.V-1.0/bocomListSkill.do`` —— 分页查询技能，
  支持 keyword/name/namespace/channel/labelSlugs/status 过滤与
  recommended/downloads/latest 排序，返回 ``RSP_BODY.result`` 原样结构；
- ``POST /EAGP.EAGP-AGENT.V-1.0/bocomExportSkill.upload`` —— 按技能名
  返回一个内含 ``SKILL.md`` 的 zip 归档（内存生成，可直接被
  ``workspace.add_skill_archive`` 解压安装）。

启动：
    python mock/mock_skillhub_server.py        # 监听 127.0.0.1:9090

配合服务端使用（两种方式任选）：
    # 1. 环境变量：routers/jiaoxin_skillhub.py 已支持 base_url 覆盖
    #    （注意 base_url 需含 EAGP 服务路径前缀，与 DEFAULT_BASE_URL 同构）
    set JIAOXIN_SKILLHUB_BASE_URL=http://127.0.0.1:9090/EAGP.EAGP-AGENT.V-1.0
    python bocom-starter/main_memory.py

    # 2. 代码直调
    async with JiaoXinSkillHub(token="mock", base_url="http://127.0.0.1:9090") as hub:
        page = await hub.list_skills(keyword="ocr")

鉴权约定：``guwp-token`` 头必须存在（值不校验），缺失返回 401。
"""
import io
import hashlib
import json
import os
import zipfile

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

DATA_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "skills.json"
)
LIST_PATH = "/EAGP.EAGP-AGENT.V-1.0/bocomListSkill.do"
DOWNLOAD_PATH = "/EAGP.EAGP-AGENT.V-1.0/bocomExportSkill.upload"
CONTENT_PATH = "/EAGP.EAGP-AGENT.V-1.0/bocomParseSkillPackageContent.do"
# 登录端点（skill/hub_auth.py LOGIN_SUFFIX）：SkillTokenProvider 启动期换
# skill-token 用。此前缺此路由 → 404 → 启动日志 SkillHubAuthError（降级）。
LOGIN_PATH = "/api/auth/login"
# SDK 会把 base_url 中的 AGENT 前缀替换为登录服务前缀后再拼 LOGIN_SUFFIX。
LOGIN_PATH_SDK = "/EAGP.EAGP-BOCOMSKILL.V-1.0/api/auth/login"

app = FastAPI(title="JiaoXin SkillHub Mock", docs_url="/mock/docs")


def _load_skills() -> list[dict]:
    """读取 mock 技能数据（每次请求重读，便于热改数据）。"""
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _parse_req_message(form: dict) -> dict:
    """从表单字段 REQ_MESSAGE 解析 JSON 信封。"""
    raw = form.get("REQ_MESSAGE")
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


def _rsp_head(success: str = "1") -> dict:
    return {
        "TRAN_SUCCESS": success,
        "TRACE_NO": "MOCK-TRACE",
        "TRACE_ID": "MOCK-TRACE-ID",
        "PROCESS_STATUS_CODE": "Y" if success == "1" else "E",
        "BIZ_TRACE_NO": None,
    }


@app.post(LOGIN_PATH)
@app.post(LOGIN_PATH_SDK)
async def login(request: Request) -> JSONResponse:
    """换发 skill-token（契约：skill/hub_auth.py ``SkillTokenProvider._login``）。

    请求体 ``{"loginName": ..., "channel": ...}``；响应
    ``{"code": 0, "data": {"skillToken", "expiresInSeconds", "channelCode"}}``。
    mock 一律放行，token 固定前缀 + 4A 摘要，TTL 30 分钟。
    """
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 - 空/坏 body 按匿名处理
        body = {}
    login_name = str((body or {}).get("loginName") or "anonymous")
    channel = str((body or {}).get("channel") or "aioffice")
    digest = hashlib.sha256(f"{login_name}@{channel}".encode("utf-8")).hexdigest()[:16]
    return JSONResponse({
        "code": 0,
        "msg": "ok",
        "data": {
            "skillToken": f"mock-skill-token-{digest}",
            "expiresInSeconds": 1800,
            "channelCode": channel,
        },
    })


_ERROR_HEAD = {
    "TRAN_SUCCESS": "0",
    "TRACE_NO": "MOCK-TRACE",
    "TRACE_ID": "MOCK-TRACE-ID",
    "PROCESS_STATUS_CODE": "E",
        "BIZ_TRACE_NO": None,
    }


def _has_token(request: Request) -> bool:
    return "skill-token" in request.headers or "guwp-token" in request.headers


@app.post(LIST_PATH)
async def list_skills(request: Request) -> JSONResponse:
    """分页查询技能：过滤 + 排序 + 分页，返回 RSP_BODY.result 原样结构。"""
    if not _has_token(request):
        return JSONResponse(
            status_code=401,
            content={"RSP_HEAD": _rsp_head("0"), "RSP_BODY": None},
        )

    form = await request.form()
    envelope = _parse_req_message(form)
    param = (envelope.get("REQ_BODY") or {}).get("param") or {}

    keyword = param.get("keyword")

    # magic keyword：模拟业务失败（HTTP 200 + TRAN_SUCCESS=0 信封），
    # 用于验证 list/download 的 502 detail 是否带出上游错误原因。
    if keyword == "mock-error":
        return JSONResponse(
            content={
                "RSP_BODY": {
                    "error": "BIZ-0001",
                    "errorMsg": "技能市场服务异常：令牌鉴权未通过（mock 模拟业务失败）",
                    "TRAN_ID": "MOCK-TRAN-ERR",
                },
                "RSP_HEAD": _ERROR_HEAD,
            },
        )

    name = param.get("name")
    namespace = param.get("namespace")
    channel = param.get("channel")
    label_slugs = param.get("labelSlugs")
    status = param.get("status")
    sort = param.get("sort")
    display_name = param.get("displayName")
    developer = param.get("developer")
    login_name = param.get("loginName")
    arena = param.get("arena")
    published_only = param.get("publishedOnly")
    my_only = param.get("myOnly")
    favorites_only = param.get("favoritesOnly")
    installed_only = param.get("installedOnly")
    source = param.get("source")
    start_date = param.get("startDate")
    end_date = param.get("endDate")
    update_start_date = param.get("updateStartDate")
    update_end_date = param.get("updateEndDate")
    page = max(int(param.get("page") or 1), 1)
    size = min(max(int(param.get("size") or 20), 1), 100)

    skills = _load_skills()

    # 过滤：keyword 模糊匹配四个文本字段；name 精确；namespace 与
    # channel/labelSlugs 均大小写不敏感（贴近上游语义）。
    def _match(item: dict) -> bool:
        if keyword:
            hay = " ".join(
                str(item.get(k) or "")
                for k in (
                    "name",
                    "displayName",
                    "description",
                    "displayDescription",
                )
            ).lower()
            if keyword.lower() not in hay:
                return False
        if name and item.get("name") != name:
            return False
        if namespace and str(item.get("namespaceName") or "").lower() != namespace.lower():
            return False
        if channel:
            wanted = {c.strip().lower() for c in channel.split(",") if c.strip()}
            owned = {str(c).lower() for c in (item.get("channels") or [])}
            if not wanted & owned:
                return False
        if label_slugs:
            wanted = {c.strip().lower() for c in label_slugs.split(",") if c.strip()}
            owned = {str(c).lower() for c in (item.get("labels") or [])}
            if not wanted & owned:
                return False
        if status and item.get("status") != status:
            return False
        if display_name and display_name.lower() not in str(
            item.get("displayName") or ""
        ).lower():
            return False
        if developer and str(item.get("developer") or "") != str(developer):
            return False
        if login_name and str(item.get("loginName") or "") != str(login_name):
            return False
        if arena and str(item.get("arena") or "") != str(arena):
            return False
        if source:
            wanted = {c.strip().lower() for c in source.split(",") if c.strip()}
            owned = {str(c).lower() for c in (item.get("channels") or [])}
            if not wanted & owned:
                return False
        # publishedOnly：mock 数据全部为已发布且未下架，仅拒绝显式 false
        # （上游语义：true=仅查已发布未下架；false 的精确行为由上游定义）。
        if published_only is False and item.get("delisted"):
            return False
        # 时间范围：与 updatedAt 比较（mock 无独立 createdAt）
        updated_at = str(item.get("updatedAt") or "")
        if start_date and updated_at[:10] < str(start_date)[:10]:
            return False
        if end_date and updated_at[:10] > str(end_date)[:10]:
            return False
        if update_start_date and updated_at[:10] < str(update_start_date)[:10]:
            return False
        if update_end_date and updated_at[:10] > str(update_end_date)[:10]:
            return False
        # myOnly/favoritesOnly/installedOnly 依赖登录用户上下文，mock
        # 无法判定，全部放行（仅保证参数链路可用）。
        return True

    matched = [s for s in skills if _match(s)]

    # 排序：downloads 按下载量，latest 按最后发布时间，其余保持数据顺序。
    if sort == "downloads":
        matched.sort(key=lambda s: s.get("downloadCount") or 0, reverse=True)
    elif sort == "latest":
        matched.sort(key=lambda s: s.get("lastPublishedAt") or "", reverse=True)

    total = len(matched)
    start = (page - 1) * size
    page_items = matched[start : start + size]

    return JSONResponse(
        content={
            "RSP_BODY": {
                "TRAN_PROCESS": "",
                "result": {
                    "pageCond": {
                        "total": total,
                        "pageSize": size,
                        "pageNo": page,
                        "orders": [
                            {"column": "updated_at", "asc": False},
                            {"column": "download_count", "asc": False},
                            {"column": "id", "asc": False},
                        ],
                    },
                    "list": page_items,
                    "arenaCounts": None,
                },
                "param": param,
                "TRAN_ID": "",
            },
            "RSP_HEAD": _rsp_head("1"),
        },
    )


@app.post(DOWNLOAD_PATH)
async def download_skill(request: Request) -> Response:
    """按技能名返回 zip 归档（内存生成，内含 <name>/SKILL.md）。"""
    if not _has_token(request):
        return Response(status_code=401, content="missing skill-token")

    form = await request.form()
    envelope = _parse_req_message(form)
    param = ((envelope.get("REQ_BODY") or {}).get("param")) or {}
    skill_name = param.get("name")
    namespace = str(param.get("namespaceSlug") or "Global")

    item = next(
        (
            s
            for s in _load_skills()
            if s.get("name") == skill_name
            and str(s.get("namespaceName") or "").lower() == namespace.lower()
        ),
        None,
    )
    if item is None:
        return Response(status_code=404, content=f"skill {skill_name!r} not found")

    skill_md = (
        f"---\n"
        f"name: {item['name']}\n"
        f"description: {item.get('description', '')}\n"
        f"---\n\n"
        f"# {item.get('displayName') or item['name']}\n\n"
        f"{item.get('description', '')}\n\n"
        f"(mock 归档，由 JiaoXin mock 服务生成)\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{item['name']}/SKILL.md", skill_md)
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{item["name"]}.zip"',
        },
    )


@app.post(CONTENT_PATH)
async def skill_content(request: Request) -> JSONResponse:
    """按技能名返回 SKILL.md 内容（RSP_BODY.result 为文本）。

    请求形态与 list/download 一致：表单字段 REQ_MESSAGE 承载 JSON 信封。
    """
    if not _has_token(request):
        return JSONResponse(
            status_code=401,
            content={"RSP_HEAD": _ERROR_HEAD, "RSP_BODY": None},
        )

    form = await request.form()
    envelope = _parse_req_message(form)
    param = (envelope.get("REQ_BODY") or {}).get("param") or {}
    skill_name = param.get("skillName")

    if skill_name == "mock-error":
        return JSONResponse(
            content={
                "RSP_BODY": {
                    "error": "BIZ-0002",
                    "errorMsg": "技能内容解析失败（mock 模拟业务失败）",
                    "TRAN_ID": "MOCK-TRAN-ERR",
                },
                "RSP_HEAD": _ERROR_HEAD,
            },
        )

    item = next(
        (s for s in _load_skills() if s.get("name") == skill_name),
        None,
    )
    if item is None:
        return JSONResponse(
            content={
                "RSP_BODY": {
                    "error": "BIZ-0003",
                    "errorMsg": f"技能 {skill_name!r} 不存在（mock）",
                    "TRAN_ID": "MOCK-TRAN-ERR",
                },
                "RSP_HEAD": _ERROR_HEAD,
            },
        )

    skill_md = (
        f"# {item.get('displayName') or item['name']}\n\n"
        f"{item.get('description', '')}\n\n"
        f"## 版本\n\n"
        + "\n".join(
            f"- {v.get('version')}（{'最新' if v.get('latest') else '历史'}）"
            for v in (item.get("versions") or [])
        )
        + "\n\n(mock 内容，由 JiaoXin mock 服务生成)\n"
    )
    return JSONResponse(
        content={
            "RSP_BODY": {
                "TRAN_PROCESS": "",
                "result": skill_md,
                "param": None,
                "TRAN_ID": "",
            },
            "RSP_HEAD": _rsp_head("1"),
        },
    )


if __name__ == "__main__":
    uvicorn.run(app, host=os.getenv("MOCK_SKILLHUB_HOST", "0.0.0.0"), port=int(os.getenv("MOCK_SKILLHUB_PORT", "9090")), log_level="INFO")
