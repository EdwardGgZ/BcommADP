# 本地 Mock 服务

从 `BocomAgentFramework/bocom-starter/mock` 复制的本地联调服务，仅用于开发验证，不进入默认 compose 基线。

## 启动

```bash
docker compose --profile mock up -d
```

默认启用 `faq`（9400）与 `ellm`（9200）；需要 GUWP 身份链路时显式启用：

```bash
docker compose --profile mock --profile mock-guwp up -d
```

服务与端口：

| 服务 | 端口 | 说明 |
| --- | --- | --- |
| `faq` | 9400 | 知识服务 FAQ 检索，平台侧 `FAQ_API_BASE_URL` 指向 `http://faq:9400/searchKnowledgeStandard.do` |
| `ellm` | 9200 | E-LLM 换证 + 模型调用，需真实上游可达 |
| `guwp` | 9300 | GUWP 用户与机构查询，仅 `mock-guwp` profile |

`SkillHub`、`JiaoXin MCP`、`Memory` 脚本已随资产复制，`start.sh` 仍可本地按需启动；容器编排只默认托管 FAQ/ELLM。

## 相对上游的改造

- `mock_guwp_server.py`、`mock_skillhub_server.py`、`mock_faq_server.py` 的监听地址改为可通过 `MOCK_*_HOST` 环境变量配置，默认 `0.0.0.0`，解决容器内 `127.0.0.1` 指向自身的问题。
- 平台容器内访问 mock 必须使用 compose service 名（如 `faq`、`ellm`、`guwp`），不得使用 `127.0.0.1`。

## 边界

- 这些 mock 不是 SDK 运行依赖，不得作为 `docker compose up -d --build` 四服务启动的前提。
- 生产环境通过 `.env.{sit,uat,prd}` 切换到行内真实服务，不启用 mock profile。
