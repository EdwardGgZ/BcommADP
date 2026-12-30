# -*- coding: utf-8 -*-
"""会话标题生成 SPI —— 示例模板（默认不生效，复制后使用）。

怎么用
------
1. 复制本文件改名（例如 ``my_title_provider.py``）；
2. 修改 ``MyTitleProvider.generate`` 的实现；
3. 在 ``runtime/micro_config/microapp_config_{sit,uat,prd}.py`` 的 ``app_env``
   里指定路径：

       SESSION_TITLE_PROVIDER_FILE=./plugins/my_title_provider.py

4. 重启项目。启动日志应出现：

       ✓ [TitleProvider] 自定义标题生成实现已启用: MyTitleProvider (source=rule)

不配 ``SESSION_TITLE_PROVIDER_FILE`` 时，走框架内置实现（调 LLM 生成，失败兜底
截取提问前 15 字）——本文件不会被自动加载。

路径约定
--------
实现**只能**放在本目录（``<starter>/src/plugins/``）。配置里只取**文件名**，
目录部分会被忽略：

| 你写 | 等价于 |
|---|---|
| ``./plugins/my_title_provider.py`` | ``<宿主根>/plugins/my_title_provider.py`` |
| ``my_title_provider.py`` | 同上 |

``plugins/`` 的判定按三个候选依次尝试（兼容不同 zipapp 打包方式）：

| # | 位置 | 适用 |
|---|---|---|
| ① | ``$PYZ_ROOT_DIR/plugins`` | ``plugins`` 与 ``micro_config`` 一起打进 pyz |
| ② | ``<agent_configs 父目录>/plugins`` | ``plugins`` 与 ``agent_configs`` 一起当数据文件解压 |
| ③ | ``<cwd>/plugins`` | 本地/普通部署（``cd bocom-starter/src`` 后启动） |

> zipapp 的 loader 会把「代码」（micro_config）和「数据」（agent_configs）解压到
> 两个不同目录，所以源码里三者同级、运行时却不同级——上面 ①② 就是为此准备。

不支持子目录：``plugins/sub/x.py`` 会按 ``x.py`` 处理（找不到就报错）。

> 框架包（``bocomagent``）**不预置任何实现**，也不会去包内目录找——所以配置里
> 出现的路径一定是使用方自己的文件。

契约要点
--------
- 文件内**有且仅有一个**继承 ``SessionTitleProvider`` 的类，否则启动报错；
- ``generate`` 必须是 ``async def``；
- 返回 ``str`` → 作为标题；返回 ``None`` / 空串 → **放弃**，交回内置实现
  （LLM + 失败兜底），不会让用户拿不到标题；
- 抛异常 → 记 warning 后同样交回内置实现，**不影响本轮对话**；
- 可以用 ``__init__`` 初始化资源（HTTP 客户端、连接池、缓存），
  并在 ``close()`` 里释放——停机时框架会调用它。

⚠️ 两个必须注意的点
--------------------
1. **禁止阻塞式调用**。标题生成跑在事件循环里，``requests`` / ``psycopg2`` /
   ``time.sleep`` 这类同步阻塞会卡住**所有并发请求**。请用 ``httpx`` /
   ``aiosqlite`` / ``asyncio.sleep``。
2. 本文件会被**以进程身份完整执行**（等于任意代码执行）。路径只能由运维配置，
   绝不能来自终端用户输入。

执行超时
--------
不需要自己实现超时：外层 ``await_title_result`` 会用 ``SESSION_TITLE_TIMEOUT``
（默认 3 秒，本项目当前配 15 秒）包住整个生成过程。超过这个时间，框架直接走
兜底并 cancel 本任务。
"""
from typing import Optional

from bocomagent.executor.session.title_provider import SessionTitleProvider


class MyTitleProvider(SessionTitleProvider):
    """示例实现：关键词规则，不调用任何模型（零成本、零延迟）。

    真实场景里通常换成「调内部标题服务」或「走另一个更便宜的模型」。
    """

    #: 会随 session_title_updated 事件下发前端，便于区分标题来源
    source = "rule"

    #: 关键词 → 标题。按顺序匹配，命中即返回。
    #:
    #: ⚠️ 词表刻意只选**纯闲聊**词汇：这些提问不会命中任何意图 / 工具 / 技能
    #: （不查行情、不查账户、不调 MCP），所以联调时能干净地验证"标题是不是由
    #: 本插件生成的"，不会被工具调用日志干扰。
    #:
    #: 反例：如果用「余额 / 股票 / 菜单 / 班车」这类业务词，虽然同样能命中，
    #: 但会同时触发意图识别 → 工具调用，测试时容易把"标题生效"和"工具执行"
    #: 两件事混在一起；而且工具失败（如 mock 没起）还会污染判断。
    _RULES: tuple[tuple[tuple[str, ...], str], ...] = (
        (("你好", "您好", "嗨", "在吗", "hello"), "日常问候"),
        (("你是谁", "你叫什么", "介绍一下你", "介绍自己"), "助手介绍"),
        (("天气", "下雨", "气温", "冷不冷", "热不热"), "天气闲聊"),
        (("心情", "开心", "难过", "无聊", "累"), "心情闲聊"),
        (("笑话", "讲个故事", "讲故事", "聊点什么"), "闲聊娱乐"),
        (("谢谢", "感谢", "辛苦了"), "致谢"),
        (("再见", "拜拜"), "结束对话"),
    )

    def __init__(self) -> None:
        # 这里可以做资源初始化。示例保持无状态，所以留空。
        # 例如：self._client = httpx.AsyncClient(timeout=2.0)
        super().__init__()

    async def generate(
        self,
        user_text: str,
        assistant_text: str,
    ) -> Optional[str]:
        """按关键词生成标题；命中不了就返回 None，交回框架默认实现。"""
        text = (user_text or "").strip()
        if not text:
            return None

        for keywords, title in self._RULES:
            if any(kw in text for kw in keywords):
                return title

        # 关键词命中不了 → 放弃，让内置 LLM 实现接手
        return None

    async def close(self) -> None:
        """释放资源。示例无资源，留空即可。"""
        # 例如：await self._client.aclose()
        return None


# ─────────────────────────────────────────────────────────────────────────────
# 另一种常见形态：调内部标题服务（骨架，按需打开）
# ─────────────────────────────────────────────────────────────────────────────
#
# class RemoteTitleProvider(SessionTitleProvider):
#     source = "remote"
#
#     def __init__(self) -> None:
#         import httpx
#         super().__init__()
#         # 复用连接池，避免每次调用都建连
#         self._client = httpx.AsyncClient(
#             base_url="http://title-service.internal",
#             timeout=2.0,
#         )
#
#     async def generate(self, user_text: str, assistant_text: str) -> Optional[str]:
#         try:
#             resp = await self._client.post(
#                 "/api/title",
#                 json={"question": user_text[:500], "answer": assistant_text[:500]},
#             )
#             resp.raise_for_status()
#             title = (resp.json() or {}).get("title")
#             return str(title).strip() or None
#         except Exception:
#             # 不在这里吞掉日志的话，框架会在 _call_provider 里打 warning 并回落
#             raise
#
#     async def close(self) -> None:
#         await self._client.aclose()
