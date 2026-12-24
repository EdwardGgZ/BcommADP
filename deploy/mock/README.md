# 本地 Mock 服务

从 `BocomAgentFramework/bocom-starter/mock` 复制的本地联调服务，仅用于开发验证，不进入 compose 编排。

## 启动

所有 mock 均通过 `start.sh` 在本地进程启动：

```bash
cd /home/zhenggong/BocomADP/deploy/mock
./start.sh                       # 默认 ELLM 9200 + Jiaoxin MCP 8080
MOCKS="faq guwp" ./start.sh      # 按需追加 FAQ 9400 / GUWP 9300
./start.sh --all                 # 全部 6 个 mock
./start.sh stop                  # 停止
```

服务与端口：

| 服务 | 端口 | 说明 |
| --- | --- | --- |
| `faq` | 9400 | 知识服务 FAQ 检索 + 知识空间目录诊断端点；平台侧 `FAQ_API_BASE_URL` / `KNOWLEDGE_API_BASE_URL` 指向 `/searchKnowledgeStandard.do`，`KNOWLEDGE_SPACE_API_URL` 指向 `/queryPageKnSpace.do`，`KNOWLEDGE_PERSONAL_CATEGORY_API_URL` 指向 `/queryCategorysByPage.do` |
| `ellm` | 9200 | E-LLM 换证 + 模型调用；接外网模型时不要启动，改为配置 `ELLM_BASE_URL` |
| `guwp` | 9300 | GUWP 用户与机构查询，身份链路验收时启动 |
| `jiaoxin-mcp` | 8080 | 行内工具网关 mock，需同步调整 `runtime/agent_configs/tool/mcp/market_data.json` |
| `skillhub` | 9090 | 技能包下载源 mock |
| `memory` | 9401 | 记忆服务 mock |

平台本地进程访问 mock 使用 `127.0.0.1`；平台仍在容器中时用宿主机可达地址（如 `host.docker.internal`），不能直接用 `127.0.0.1`。

`ellm` 转发内部真实模型需要上游 api-key：`start.sh` 未显式传入 `MOCK_ELLM_UPSTREAM_KEY` 时，会自动读取 git 忽略的 `deploy/.env` 中的 `ELLM_API_KEY`（源码不内置真实 key），也可用 `MOCK_ELLM_UPSTREAM_KEY=... ./start.sh` 覆盖。

## 相对上游的改造

- `start.sh` 默认将 ELLM / Jiaoxin-MCP / FAQ / Memory 绑定到 `127.0.0.1`，可分别用 `MOCK_ELLM_HOST` / `MOCK_JIAOXIN_HOST` / `MOCK_FAQ_HOST` / `MOCK_MEMORY_HOST` 覆盖；GUWP / SkillHub 通过 `MOCK_GUWP_HOST` / `MOCK_SKILLHUB_HOST` 配置。平台在容器中访问本地 mock 时，需把对应 HOST 设为 `0.0.0.0` 或宿主机可达地址，平台侧 URL 用 `host.docker.internal`。

## 边界

- 这些 mock 不是 SDK 运行依赖，不得作为 `docker compose up -d --build` 四服务启动的前提。
- 生产环境通过 `.env.{sit,uat,prd}` 切换到行内真实服务，不启动本地 mock。
- 知识空间目录端点（`/queryPageKnSpace.do`、`/queryCategorysByPage.do`）返回的样本来自 `data/knowledge_spaces.json`，仅用于本地外网环境下的页面联调；行内真实基础设施不作为平台代码内的数据兜底。
