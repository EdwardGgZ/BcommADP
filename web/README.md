# BocomADP 控制台前端

该目录保留原 AgentScope 通用控制台前端，作为 BocomADP 平台管理端 UI 基线。

目录来源：

```text
legacy/agentscope-with-early-adapter:examples/web_ui/frontend
```

当前容器构建：

```bash
docker build -t bocomadp-console ./web
```

容器内 nginx 将 `/api` 代理到 `platform:8012`，并开启 SSE 长连接所需配置。

前端内部 API 路径仍沿用旧架构接口，后续需逐步适配到 SDK manage API 与平台兼容路由。
