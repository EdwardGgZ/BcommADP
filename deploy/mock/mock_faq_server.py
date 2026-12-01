# -*- coding: utf-8 -*-
"""知识服务平台混合检索接口 mock（本地联调用，替代真实知识服务平台）。

模拟 FAQ 短路消费的唯一接口（路径与真实平台一致，仅 base_url 不同）：

- ``POST /searchKnowledgeStandard.do`` —— 混合检索（FAQ 短路限定 qaType=[1]），
  ``application/x-www-form-urlencoded`` 表单：keyword / userCode / searchType /
  qaType / spaceCodeList / teamSpaceCodeList / psnlSpaceCodeId / caller（必传），
  可选参数（textTopN / vectorMinScore 等）原样接收不校验。

匹配语义（模拟"向量召回"，便于测试阈值行为）：
- 对数据文件 ``faq.json`` 的每个条目，用 difflib.SequenceMatcher 计算
  keyword 与 paraTitle（FAQ 标准问法）的相似度作为 score（0~1）；
- score >= vectorMinScore（可选参数，缺省 0）的条目按分数降序进入
  ``vectorGroupList``（最多 5 条）；``textGroupList`` 留空；
- 条目可带 ``qaType``（默认 "FAQ"），放少量 "QP"/"TRIPLES" 样本供前端
  /消费侧验证「只认 FAQ」逻辑。

错误注入（keyword magic 值，演练 fail-open 语义）：
- ``mock-500``     -> HTTP 500；
- ``mock-badjson`` -> HTTP 200 + 非 JSON 文本；
- ``mock-timeout`` -> 延迟 5 秒后再回包（配合 FAQ_API_TIMEOUT 触发超时）。

延时参数（--delay，默认 0.3 秒）：每次远程检索人为增加固定耗时，
使「远程检索」与「Redis 缓存直读（毫秒级）」在前端体感/日志耗时上
可明确区分——同一问题第二次提问若明显变快且日志为「缓存命中」，
即证明缓存链路生效。

启动（在仓库根执行）：
    python bocom-starter/mock/mock_faq_server.py            # 监听 127.0.0.1:9400，延时 0.3s
    python bocom-starter/mock/mock_faq_server.py --port 9410 --delay 0.5

配合服务端使用（.env 或环境变量）：
    FAQ_ENABLED=true
    FAQ_API_BASE_URL=http://127.0.0.1:9400/searchKnowledgeStandard.do
    FAQ_PARAMS={"spaceCodeList": ["SP0000001"], "teamSpaceCodeList": ["SP1000001"], "psnlSpaceCodeId": "", "caller": "TEST_FAQ"}

已实现的平台侧语义（尽量贴近真实环境）：
- 检索空间：``spaceCodeList`` / ``teamSpaceCodeList`` / ``psnlSpaceCodeId``
  三者的并集限定检索范围，条目须带 ``spaceCode``（见 data/faq.json）落在
  该集合内才保留；三者全为空时不过滤（方便手工 curl 调试）；
- 过滤条件组（规范 2.2）：``domainTagList`` / ``customizedTagList`` 要求
  与条目的 ``domainTags`` / ``customTags``（见 data/faq.json）有交集才保留；
  ``sourceOrgId`` 要求与条目 ``sourceOrgId`` 等值。列表参数按 JSON 数组
  字符串解析（如 '["账户服务"]'，与 spaceCodeList 同风格），解析失败视为
  未传该过滤条件；
- ``vectorMinScore``：低于该分数的条目不进入召回列表；
- ``qaType=[1]``：只返回 FAQ 类型条目（QP/TRIPLES 样本用于验证消费侧
  「只认 FAQ」逻辑，不会被本 mock 返回——见 _match_filters 的 qaType 处理）。

辅助端点（仅供调试，真实平台没有）：
- ``GET /healthz``       —— 存活探针；
- ``GET /mock/stats``    —— 请求计数与最近一次表单；
- ``POST /mock/reset``   —— 计数归零。
"""
import argparse
import difflib
import json
import os
import time
from urllib.parse import parse_qs

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

DATA_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "faq.json"
)

SEARCH_PATH = "/searchKnowledgeStandard.do"

app = FastAPI(title="FAQ Knowledge Platform Mock", docs_url="/mock/docs")

#: 简单统计（供 /mock/stats 与「零请求」断言读取）
_stats = {"request_count": 0, "last_form": {}, "last_keyword": ""}

#: 远程检索模拟耗时（秒），由 --delay 启动参数覆盖；默认 0 保证单测导入本模块时零延时
_REMOTE_DELAY = 0.0


def _load_faqs() -> list:
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def _similar(keyword: str, question: str) -> float:
    """difflib 相似度近似向量召回分数（0~1）。"""
    if not keyword or not question:
        return 0.0
    return round(difflib.SequenceMatcher(
        None, keyword.strip(), question.strip(),
    ).ratio(), 4)


def _entry(item: dict, score: float) -> dict:
    """按规范 3.2 的条目结构组装响应切片（过滤字段不出现在响应里）。"""
    return {
        "paraId": item.get("paraId", ""),
        "content": item.get("content", ""),
        "score": score,
        "paraTitle": item.get("paraTitle", ""),
        "qaType": item.get("qaType", "FAQ"),
        "fileId": item.get("fileId", "doc-faq-mock"),
        "fileName": item.get("fileName", "FAQ知识库mock.pdf"),
        "sourceOrgId": item.get("sourceOrgId", "1000000002"),
    }


def _parse_json_list(raw: str) -> list:
    """解析 JSON 数组字符串表单值（如 '["账户服务"]'）；非数组/解析失败返回空。"""
    if not raw:
        return []
    try:
        value = json.loads(raw)
        return value if isinstance(value, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def _requested_spaces(form: dict) -> set:
    """汇总请求指定的检索空间：部门空间 ∪ 团队空间 ∪ 个人空间。

    三个 space 参数都是必传字段（可能为空串/空数组）：空串与空数组不贡献
    任何空间；全部为空时返回空集合，调用方据此视为「未限定范围」。
    """
    spaces = set()
    for key in ("spaceCodeList", "teamSpaceCodeList"):
        spaces.update(s for s in _parse_json_list(form.get(key, "")) if s)
    psnl = (form.get("psnlSpaceCodeId") or "").strip()
    if psnl:
        spaces.add(psnl)
    return spaces


def _match_filters(item: dict, form: dict) -> bool:
    """过滤条件组（规范 2.2）：全部满足才保留。

    - qaType（规范必传，如 [1]）：类型白名单，1=FAQ / QP / TRIPLES；
      数据里的 QP/TRIPLES 样本在 qaType=[1] 时被排除（真实平台语义）；
    - spaceCodeList / teamSpaceCodeList / psnlSpaceCodeId：条目 ``spaceCode``
      须落在请求指定的空间集合内（真实平台按空间收窄检索范围）；
      三个参数全为空时不过滤（本地手工 curl 不带参数的便利简化）；
    - domainTagList / customizedTagList：与条目标签数组有交集即通过，
      传空数组/未传/解析失败视为未过滤；
    - sourceOrgId：等值匹配，未传视为未过滤。
    """
    qa_requested = _parse_json_list(form.get("qaType", ""))
    if qa_requested:
        allowed = {
            {"1": "FAQ", 1: "FAQ"}.get(t, t) for t in qa_requested
        }
        if item.get("qaType", "FAQ") not in allowed:
            return False

    spaces = _requested_spaces(form)
    if spaces and item.get("spaceCode") not in spaces:
        return False

    domain = _parse_json_list(form.get("domainTagList", ""))
    if domain and not set(domain) & set(item.get("domainTags") or []):
        return False

    custom = _parse_json_list(form.get("customizedTagList", ""))
    if custom and not set(custom) & set(item.get("customTags") or []):
        return False

    org = (form.get("sourceOrgId") or "").strip()
    if org and item.get("sourceOrgId") != org:
        return False

    return True


@app.post(SEARCH_PATH)
async def search_knowledge(request: Request) -> Response:
    body = (await request.body()).decode("utf-8")
    form = {k: v[0] for k, v in parse_qs(body, keep_blank_values=True).items()}
    keyword = form.get("keyword", "")
    _stats["request_count"] += 1
    _stats["last_form"] = form
    _stats["last_keyword"] = keyword

    # ---- 错误注入（magic 值） ----
    if keyword == "mock-500":
        return Response(content="mock error", status_code=500)
    if keyword == "mock-badjson":
        return Response(content="not-json-at-all", media_type="application/json")
    if keyword == "mock-timeout":
        time.sleep(5.0)
        return JSONResponse({"result": {"vectorGroupList": [], "textGroupList": []}})

    # ---- 模拟向量召回：相似度排序，取前 5 条 ----
    min_score = 0.0
    try:
        min_score = float(form.get("vectorMinScore") or 0.0)
    except ValueError:
        pass

    hits = []
    for item in _load_faqs():
        if not _match_filters(item, form):
            continue
        score = _similar(keyword, item.get("paraTitle", ""))
        if score >= min_score and score > 0:
            hits.append((score, item))
    hits.sort(key=lambda pair: pair[0], reverse=True)

    # 模拟真实平台的检索耗时（--delay 可调），与毫秒级的缓存直读形成可观测区分
    if _REMOTE_DELAY > 0:
        time.sleep(_REMOTE_DELAY)

    return JSONResponse({
        "result": {
            "vectorGroupList": [_entry(item, score) for score, item in hits[:5]],
            "textGroupList": [],
            "rerankResultList": [],
            "rerankResultStatus": 0,
        }
    })


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok", "request_count": _stats["request_count"]}


@app.get("/mock/stats")
async def stats() -> dict:
    return _stats


@app.post("/mock/reset")
async def reset() -> dict:
    _stats["request_count"] = 0
    _stats["last_form"] = {}
    _stats["last_keyword"] = ""
    return {"status": "reset"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="FAQ knowledge platform mock")
    parser.add_argument("--host", default=os.getenv("MOCK_FAQ_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=9400)
    parser.add_argument(
        "--delay", type=float, default=0.3,
        help="每次远程检索的模拟耗时（秒），默认 0.3，用于与缓存直读区分",
    )
    args = parser.parse_args()
    _REMOTE_DELAY = args.delay
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
