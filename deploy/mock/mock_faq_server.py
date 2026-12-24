# -*- coding: utf-8 -*-
"""知识服务平台混合检索接口 mock（本地联调用，替代真实知识服务平台）。

模拟 FAQ 短路消费的唯一接口（路径与真实平台一致，仅 base_url 不同）：

- ``POST /searchKnowledgeStandard.do`` —— 混合检索（FAQ 短路限定 qaType=[0]），
  ``application/x-www-form-urlencoded`` 表单，单字段 ``REQ_MESSAGE`` 承载 JSON
  报文（``REQ_HEAD`` 空对象 + ``REQ_BODY.param``；keyword / userCode /
  searchType / qaType / spaceCodeList / teamSpaceCodeList / psnlSpaceCodeId /
  caller 必传），可选参数（textTopN / vectorMinScore 等）从 ``param``
  原样读取不校验，参数保持原生 JSON 类型（数组/数字/布尔）。

匹配语义（模拟"向量召回"，便于测试阈值行为）：
- 对数据文件（``data/faq.json`` + ``data/knowledge.json``）的每个条目，
  用 difflib.SequenceMatcher 计算 keyword 与 paraTitle 的相似度（0~1）；
- FAQ 样本（qaType=FAQ）只看标题相似度，保持既有短路行为不变；知识切片
  （qaType=QP）额外看正文相似度并给关键词命中加成——条款类切片与真实问法
  不会逐字相似，只算标题会让 mock 长期零命中；
- score >= vectorMinScore（可选参数，缺省 0）的条目按分数降序进入
  ``vectorGroupList``（最多 5 条）；``textGroupList`` 留空；
- 条目可带 ``qaType``（默认 "FAQ"），放少量 "QP"/"TRIPLES" 样本供前端
  /消费侧验证「只认 FAQ」逻辑。

同一端口同时服务两个模块：FAQ 短路（qaType=[0]）只认 FAQ 样本，knowledge
模块（不带 qaType）按 ``space_codes``（默认 SP0000211）命中知识切片，两侧
靠 qaType + spaceCode 天然隔离，互不串数据。

另提供知识空间目录的两个诊断端点（供本地外网环境下知识库页面联调，数据来自
``data/knowledge_spaces.json``，均为本地诊断样本、不进入平台库）：

- ``POST /queryPageKnSpace.do`` —— 企业/团队知识空间目录，按 ``spaceCategory`` 过滤分页；
- ``POST /queryCategorysByPage.do`` —— 个人知识分类目录，按页返回。

两者均遵循与检索相同的 ``REQ_MESSAGE`` 表单 + ``RSP_HEAD``/``RSP_BODY.result`` 契约。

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
  ``sourceOrgId`` 要求与条目 ``sourceOrgId`` 等值。数组/数字/布尔参数按
  原生 JSON 类型读取（如 domainTagList 为 ["账户服务"]），解析失败视为
  未传该过滤条件；
- ``vectorMinScore``：低于该分数的条目不进入召回列表；
- ``qaType=[0]``：只返回 FAQ 类型条目（0=Faq / 1=QP / 2=图谱三值语义对应
  qaType="FAQ"，QP/TRIPLES 样本用于验证消费侧「只认 FAQ」逻辑，不会被本
  mock 返回——见 _match_filters 的 qaType 处理）。

辅助端点（仅供调试，真实平台没有）：
- ``GET /healthz``       —— 存活探针；
- ``GET /mock/stats``    —— 请求计数与最近一次 param 参数；
- ``POST /mock/reset``   —— 计数归零。
"""
import argparse
import difflib
import json
import os
import time
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

#: FAQ 短路样本（qaType=FAQ），消费侧按 qaType=[0] 限定，只会命中这里
DATA_FILE = os.path.join(_DATA_DIR, "faq.json")
#: 知识库切片样本（qaType=QP，spaceCode=SP0000211），供 knowledge 模块
#: cross_search 联调；与 FAQ 共用同一端口，靠 spaceCode 隔离
KNOWLEDGE_FILE = os.path.join(_DATA_DIR, "knowledge.json")

SEARCH_PATH = "/searchKnowledgeStandard.do"
SPACE_PATH = "/queryPageKnSpace.do"
PERSONAL_CATEGORY_PATH = "/queryCategorysByPage.do"
SPACES_FILE = os.path.join(_DATA_DIR, "knowledge_spaces.json")

app = FastAPI(title="FAQ Knowledge Platform Mock", docs_url="/mock/docs")

#: 简单统计（供 /mock/stats 与「零请求」断言读取）
_stats = {"request_count": 0, "last_form": {}, "last_keyword": ""}

#: 远程检索模拟耗时（秒），由 --delay 启动参数覆盖；默认 0 保证单测导入本模块时零延时
_REMOTE_DELAY = 0.0

def _load_items() -> list:
    """合并 FAQ 样本与知识库切片；单个文件缺失/损坏只跳过该文件。"""
    items: list = []
    for path in (DATA_FILE, KNOWLEDGE_FILE):
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[warn] 跳过数据文件 {path}: {exc}")
            continue
        if isinstance(loaded, list):
            items.extend(loaded)
    return items


def _similar(keyword: str, question: str) -> float:
    """difflib 相似度近似向量召回分数（0~1）。"""
    if not keyword or not question:
        return 0.0
    return round(difflib.SequenceMatcher(
        None, keyword.strip(), question.strip(),
    ).ratio(), 4)


def _bigrams(text: str) -> set:
    """字符二元组集合，用于判断关键词是否真的与切片有实词交集。"""
    text = (text or "").strip()
    return {text[i:i + 2] for i in range(len(text) - 1)} if len(text) > 1 else set()


def _score(keyword: str, item: dict) -> float:
    """单条相似度：FAQ 样本只看标题（既有短路行为不变）；知识切片另看正文。

    知识切片是整段条款，真实问法（如「我买的产品能提前赎回吗」）与切片标题
    不会逐字相似；只算标题 ratio 会让 mock 长期零命中，因此在正文相似度与
    关键词命中上做加成，模拟真实平台的语义召回。

    同时用字符二元组交集做相关性下限：difflib 对任意两段中文都会给出一个
    非零分（共享常见字），不加下限会让「完全无关的问题」也召回 5 条，无法
    演示「未检索到相关知识」的降级路径。
    """
    title = item.get("paraTitle", "")
    score = _similar(keyword, title)
    if item.get("qaType", "FAQ") == "FAQ":
        return score

    kw = (keyword or "").strip()
    content = item.get("content") or ""
    kw_tokens = _bigrams(kw)
    if not kw_tokens:
        return score

    title_overlap = len(kw_tokens & _bigrams(title))
    body_overlap = len(kw_tokens & _bigrams(title + content))
    if body_overlap < (2 if len(kw) >= 5 else 1):
        return 0.0

    # 标题命中权重高于正文：问「跨行转账到账时间」应优先命中同名条款，
    # 而不是正文里顺带提到「跨行转账」的限额规则。
    boost = max(
        min(0.96, 0.60 + 0.08 * title_overlap),
        min(0.90, 0.50 + 0.04 * body_overlap),
    )
    if kw in title:
        boost = max(boost, 0.94)
    elif kw in content:
        boost = max(boost, 0.74)
    return max(score, round(_similar(kw, content) * 0.7, 4), round(boost, 4))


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


def _parse_json_list(raw) -> list:
    """归一化 JSON 数组：原生 list 直接返回；字符串值（如 '["账户服务"]'）
    解析后返回；非数组/解析失败返回空。"""
    if raw is None:
        return []
    if isinstance(raw, list):
        return raw
    if not isinstance(raw, str):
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
    psnl = form.get("psnlSpaceCodeId") or ""
    if isinstance(psnl, list):
        spaces.update(s for s in psnl if s)
    elif str(psnl).strip():
        spaces.add(str(psnl).strip())
    return spaces


def _match_filters(item: dict, form: dict) -> bool:
    """过滤条件组（规范 2.2）：全部满足才保留。

    - qaType（规范必传，如 [0]）：类型白名单，0=Faq / 1=QP / 2=图谱；
      数据里的 QP/TRIPLES 样本在 qaType=[0] 时被排除（真实平台语义）；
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
            {"0": "FAQ", 0: "FAQ"}.get(t, t) for t in qa_requested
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

    org = form.get("sourceOrgId") or ""
    if isinstance(org, str):
        org = org.strip()
    if org and str(item.get("sourceOrgId")) != str(org):
        return False

    return True

@app.post(SEARCH_PATH)
async def search_knowledge(request: Request) -> Response:
    form = await request.form()
    message = form.get("REQ_MESSAGE")
    payload: Any = None
    if isinstance(message, str) and message.strip():
        try:
            payload = json.loads(message)
        except json.JSONDecodeError:
            payload = None
    if not isinstance(payload, dict):
        return JSONResponse(
            {
                "RSP_HEAD": {
                    "TRAN_SUCCESS": "0",
                    "TRAN_MSG": "REQ_MESSAGE missing or not a JSON object",
                }
            },
            status_code=400,
        )
    param = (payload.get("REQ_BODY") or {}).get("param") or {}
    if not isinstance(param, dict):
        return JSONResponse(
            {"RSP_HEAD": {"TRAN_SUCCESS": "0", "TRAN_MSG": "REQ_BODY.param missing"}},
            status_code=400,
        )
    keyword = param.get("keyword", "")
    _stats["request_count"] += 1
    _stats["last_form"] = param
    _stats["last_keyword"] = keyword

    # ---- 错误注入（magic 值） ----
    if keyword == "mock-500":
        return Response(content="mock error", status_code=500)
    if keyword == "mock-badjson":
        return Response(content="not-json-at-all", media_type="application/json")
    if keyword == "mock-timeout":
        time.sleep(5.0)
        return JSONResponse({"RSP_BODY": {"result": {"vectorGroupList": [], "textGroupList": []}}})

    # ---- 模拟向量召回：相似度排序，取前 5 条 ----
    min_score = 0.0
    try:
        min_score = float(param.get("vectorMinScore") or 0.0)
    except ValueError:
        pass

    hits = []
    for item in _load_items():
        if not _match_filters(item, param):
            continue
        score = _score(keyword, item)
        if score >= min_score and score > 0:
            hits.append((score, item))
    hits.sort(key=lambda pair: pair[0], reverse=True)

    # 模拟真实平台的检索耗时（--delay 可调），与毫秒级的缓存直读形成可观测区分
    if _REMOTE_DELAY > 0:
        time.sleep(_REMOTE_DELAY)

    return JSONResponse({
        "RSP_HEAD": {"TRAN_SUCCESS": "1", "TRAN_MSG": "success"},
        "RSP_BODY": {
            "result": {
                "vectorGroupList": [_entry(item, score) for score, item in hits[:5]],
                "textGroupList": [],
                "rerankResultList": [],
                "rerankResultStatus": 0,
            }
        }
    })

def _load_spaces() -> dict:
    """加载知识空间目录样本；缺失/损坏时返回空目录。"""
    if not os.path.isfile(SPACES_FILE):
        return {"spaces": [], "personal_categories": []}
    try:
        with open(SPACES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[warn] 跳过知识空间目录文件 {SPACES_FILE}: {exc}")
        return {"spaces": [], "personal_categories": []}
    if not isinstance(data, dict):
        return {"spaces": [], "personal_categories": []}
    return data


async def _gateway_param(request: Request) -> tuple[dict | None, Response | None]:
    """解析知识空间目录网关通用报文（REQ_MESSAGE 表单承载 JSON）。"""
    form = await request.form()
    message = form.get("REQ_MESSAGE")
    payload: Any = None
    if isinstance(message, str) and message.strip():
        try:
            payload = json.loads(message)
        except json.JSONDecodeError:
            payload = None
    if not isinstance(payload, dict):
        return None, JSONResponse(
            {
                "RSP_HEAD": {
                    "TRAN_SUCCESS": "0",
                    "TRAN_MSG": "REQ_MESSAGE missing or not a JSON object",
                }
            },
            status_code=400,
        )
    param = (payload.get("REQ_BODY") or {}).get("param") or {}
    if not isinstance(param, dict):
        return None, JSONResponse(
            {"RSP_HEAD": {"TRAN_SUCCESS": "0", "TRAN_MSG": "REQ_BODY.param missing"}},
            status_code=400,
        )
    return param, None


def _page_slice(items: list, param: dict) -> tuple[list, int]:
    """按分页参数切片（pageNum 1-based，offSet 为兼容字段不参与偏移）。"""
    try:
        page_num = max(int(param.get("pageNum") or 1), 1)
    except (TypeError, ValueError):
        page_num = 1
    try:
        page_size = max(int(param.get("pageSize") or 20), 1)
    except (TypeError, ValueError):
        page_size = 20
    start = (page_num - 1) * page_size
    return items[start:start + page_size], len(items)


@app.post(SPACE_PATH)
async def query_page_kn_space(request: Request) -> Response:
    """模拟原平台 queryPageKnSpace.do（企业/团队知识空间目录）。"""
    param, err = await _gateway_param(request)
    if err is not None:
        return err
    spaces = _load_spaces().get("spaces") or []
    category = param.get("spaceCategory")
    if category is not None and category != "":
        try:
            category = int(category)
            spaces = [s for s in spaces if int(s.get("spaceCategory") or 0) == category]
        except (TypeError, ValueError):
            pass
    page, total = _page_slice(spaces, param)
    return JSONResponse({
        "RSP_HEAD": {"TRAN_SUCCESS": "1", "TRAN_MSG": "success"},
        "RSP_BODY": {"result": {
            "data": [{"spaceInfo": s} for s in page],
            "total": total,
        }},
    })


@app.post(PERSONAL_CATEGORY_PATH)
async def query_categorys_by_page(request: Request) -> Response:
    """模拟原平台 queryCategorysByPage.do（个人知识分类目录）。"""
    param, err = await _gateway_param(request)
    if err is not None:
        return err
    categories = _load_spaces().get("personal_categories") or []
    page, total = _page_slice(categories, param)
    return JSONResponse({
        "RSP_HEAD": {"TRAN_SUCCESS": "1", "TRAN_MSG": "success"},
        "RSP_BODY": {"result": {"infos": page, "total": total}},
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
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9400)
    parser.add_argument(
        "--delay", type=float, default=0.3,
        help="每次远程检索的模拟耗时（秒），默认 0.3，用于与缓存直读区分",
    )
    args = parser.parse_args()
    _REMOTE_DELAY = args.delay
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")