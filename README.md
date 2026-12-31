# BocomADP

BocomADP 是基于 `BocomAgentFramework` SDK 的智能体开发平台集成框架。平台面向多个业务场景，以 `agent_id` 区分智能体，各场景使用自有前端；SDK 自带 UI 仅用于调试，不作为平台前端基线。

当前仓库已从原 AgentScope 平台源码重置为干净的 SDK 集成基线。旧架构源码保留在归档 tag 中：

- `upstream/agentscope-feat-261016`：原 AgentScope `feat-261016` 基线
- `legacy/agentscope-with-early-adapter`：旧基线 + 早期适配代码

## 目录结构

```text
AGENTS.md                      项目约定
docs/                          现状解读、迁移影响清单、待讨论事项
openspec/                      变更提案、设计、任务
src/bocomadp/                  平台集成包
  config.py                    SDK 地址、manage 前缀、管理端 token 配置
  ids.py                       agent_id ↔ agent_code 映射
  migration.py                 存量 Agent 数据迁移
  config_mount/                SDK 配置文件生成与挂载
  sdk/manage_client.py         SDK /api/manage 客户端
  scenarios/                   通用场景适配框架（注册/契约/事件/状态/身份）
  scenarios_builtin/           内置场景实现，按 scene_code 分目录隔离
  services/                    Agent / Skill / Tool / 编排映射服务
  routers/                     平台管理端 HTTP 路由（不含场景业务）
  app.py                       平台应用装配入口
tests/                         单元测试
scripts/migrate_agents.py      存量数据迁移 CLI
config/                        依赖冻结与本地存储配置
runtime/                       SDK starter 运行资产与容器启动入口
deploy/Dockerfile              平台容器镜像
deploy/Dockerfile.sdk-update   内网 SDK 同步替换镜像
deploy/docker-compose.yml      OceanBase + Redis + MinIO + 平台（唯一 compose 入口，模式由 .env 切换）
deploy/.env.prd                生产配置参考模板（部署时写入 deploy/.env）
deploy/k8s/                    K8s 沙箱镜像与本地联调脚本（本地配置不提交）
deploy/oceanbase/init/         OceanBase 初始化脚本（01 建 bocomagent / bocomadp 两库，02 SDK 1.3.5 全量基线）
deploy/mock/                   本地 Mock 服务（按 profile 启用）
deploy/.env.example            compose 变量示例（实际 deploy/.env 不提交）
docs/                          现状解读、迁移说明与部署运维文档
wheels/                        whl 制品目录（随仓库提交，版本与 SDK 基线一致）
```

## 安装

依赖版本已冻结在 `config/sdk-requirements.txt`：

```text
bocom-euvd-bocomagent==1.3.5
agentscope==2.0.11
```

制品来源：

- 行内发行包 `bocom-euvd-bocomagent` 与 `BocomAgentFramework` tag `v1.3.5` 代码逻辑一致，仅发行名不同（内网补全 microapp 等定制逻辑），导入名仍为 `bocomagent`；
- SDK 制品以本地 whl 形式放在 `wheels/bocom_euvd_bocomagent-1.3.5-py3-none-any.whl`。`deploy/Dockerfile` 用于外网全量构建（SDK 从本地 `wheels/` 安装，其余依赖走默认公网源）；`deploy/Dockerfile.sdk-update` 用于仅更新 SDK 版本，兼容内网依赖源（`DEP_SOURCE=internal`，固定 `http://afty.bocomm.tst/repo/api/pypi/pypi-public/simple`）、公网源（`DEP_SOURCE=public`）和本地 whl（`DEP_SOURCE=local`）；补充依赖 whl 可放在 `wheels/`；
- 平台启动装配/配置/中间件已切到 1.3.5：全量构建用 `deploy/Dockerfile`，增量替换 SDK 用 `deploy/Dockerfile.sdk-update`。

## 配置

本地存储基线见 `config/local-storage.env`：

- `CONFIG_SOURCE=database`
- `CONFIG_SEED_FROM_FILES=true`
- OceanBase（MySQL 模式）：SDK 库 `bocomagent`，平台库 `bocomadp`（端口 `2881`）
- Redis：`127.0.0.1:6379`

平台对外接口统一使用 `agent_id`，内部映射为 SDK 的 `agent_code`。SDK 生成的字符串 `agent_id` 不作为平台业务字段。

## 配置挂载

平台可以把 Agent / Skill 配置渲染为 SDK 可读取的文件：

```python
from pathlib import Path
from bocomadp import install_config, plan_from_agents

plan = plan_from_agents(agent_items, skill_items)
install_config(plan, Path("/path/to/bocom-starter/src"))
```

生成文件：

- `agent_configs/agents.yml`
- `agent_configs/skills.yml`
- `agent_configs/middlewares.yml`
- `agent_configs/remote_expose.yml`
- `micro_config/.env.bocomadp`

以上文件供存量数据迁移 CLI 使用；1.3.5 运行时配置已迁到
`runtime/micro_config/microapp_config_{ENV}.py`，不再读取
`middlewares.yml` 或 `.env.*` 文件。

## 存量数据迁移

```bash
python scripts/migrate_agents.py \
  --input agents.json \
  --sdk-src /path/to/bocom-starter/src \
  --payloads-out manage_payloads.json
```

输入支持：

- Agent 数组；
- `{"agents": [...], "skills": [...]}` 对象。

输出：

- SDK 配置目录；
- manage API 创建载荷。

## 测试

```bash
PYTHONPATH=src python -m unittest discover -s tests -t . -p 'test_bocomadp_*.py' -v
```

## 容器部署

仓库已包含 SDK starter 的运行资产（`runtime/`），不复制整个 SDK 源码；SDK 通过 whl 安装。

- `runtime/agent_configs/`：agents.yml、skills.yml、remote_expose.yml 及意图/HITL/技能资产。
- `runtime/middlewares/`、`runtime/plugins/`、`runtime/tools/`、`runtime/models/`：平台侧扩展点；中间件按 1.3.5 registry 协议由 `MIDDLEWARE_MODULES` 点名模块路径、参数内化在 `_DEFAULTS`，无 `middlewares.yml`。
- `runtime/micro_config/microapp_config_{ENV}.py`（当前有 sit / uat / local / prd）：业务/SDK 外部服务配置真实源（导出 `microapp_config` 与 `app_env`，经 `register_app_env` 注入 `AppEnvSource`，不写 `os.environ`）；`ENV` 直接匹配同名 `microapp_config_<env>.py`（不设默认 sit），`uat` 与 `sit` 逻辑一致，`local` 外部服务指向 `deploy/mock` 本地 mock 服务；数据库、Redis、沙箱与模型接入由平台部署 env（`deploy/.env`）提供，SDK 直接复用同名环境变量，不再读取 `.env.*`。
- `runtime/main.py`：SDK app + 平台管理路由的启动入口。

前后端分离部署（推荐）：

```bash
# 1. 外网全量构建：deploy/Dockerfile 从本地 wheels/ 安装 SDK whl，其余依赖走默认公网源；
#    SDK 升级可用 deploy/Dockerfile.sdk-update（DEP_SOURCE=internal|public|local）

# 2. 准备环境文件：compose 默认只读取 deploy/.env；
#    本地复制 deploy/.env.example 为 deploy/.env，生产参考 deploy/.env.prd 填写 deploy/.env

# 3. 初始化/重建 OceanBase 数据（新平台未上生产，不做增量升级）：
#    compose 首次初始化数据卷时会自动执行 deploy/oceanbase/init/02-bocomagent-baseline.sql；
#    如复用旧数据卷，先清空：docker compose -f deploy/docker-compose.yml down -v

# 4. 一键启动后端（compose 自动创建 bocomadp-net，等待 OceanBase/Redis/MinIO 健康后启动 platform）
cd /home/zhenggong/BocomADP
docker compose -f deploy/docker-compose.yml up -d
#    或在 deploy 目录直接执行：docker compose up -d
#    环境差异由 deploy/.env 中的 ENV=sit|prd 等参数控制，不通过 --env-file 切换文件

# 5. 构建前端（agent_platform 独立工程）
cd /home/zhenggong/agent_platform
npm ci --registry=https://registry.npmmirror.com && npm run build

# 6. 启动前端（4001），镜像 bocomadp-console:latest（nginx 载体，不重建），
#    dist 由 ../../dist 挂载；本地联调用 local 配置，生产用默认配置
cd /home/zhenggong/agent_platform/deploy/4001
docker compose -f docker-compose.local.yml up -d   # 本地：连 bocomadp-net 内 platform:8012
# docker compose -f docker-compose.yml up -d       # 生产：nginx.conf 指向后端服务器 IP:8012

# 7. 访问
#    前端 http://<host>:4001/bocom_adp_frontend/
#    后端 http://<host>:8012/api/manage/agents
```

开发态后端 `src/bocomadp` 与 `runtime/` 挂载进容器，改代码后 `docker compose -f deploy/docker-compose.yml restart platform` 即生效，无需重建镜像。前端 nginx 配置位于独立前端工程 `agent_platform/deploy/4001/nginx.conf`，通过 `nginx -s reload` 生效。

查看日志：

```bash
cd /home/zhenggong/BocomADP && docker compose -f deploy/docker-compose.yml logs -f platform
cd /home/zhenggong/agent_platform/deploy/4001 && docker compose -f docker-compose.yml logs -f
```
```

服务地址：

- 控制台前端：`http://localhost:3000`
- 平台 API：`http://localhost:8012`
- MySQL：`localhost:3306`，库 `bocomagent`
- Redis：`localhost:6379`

控制台前端使用独立工程 `/home/zhenggong/agent_platform`（React + antd，`vite base=/bocom_adp_frontend/`），先在该目录 `npm ci && npm run build` 生成 `dist/`，由 `deploy/4001` 的 compose 挂载到 nginx 静态根。前端镜像与后端统一命名为 `bocomadp-<组件>:latest`（前端 `bocomadp-console:latest`，后端 `bocomadp-platform:latest`），镜像只作 nginx 载体、不重建，更新页面只需重新 build `dist/`。`deploy/4001` 提供两套编排，镜像均为 `bocomadp-console:latest`：本地联调 `docker-compose.local.yml` + `nginx.local.conf`（`$platform_upstream=platform:8012`，共享 `bocomadp-net`）；生产 `docker-compose.yml` + `nginx.conf`（`$platform_upstream` 指向后端服务器 `IP:8012`），改后端地址后 `nginx -s reload` 即可生效。

## 工作台能力配置

本地联调与生产切换只改配置，不写分支代码。唯一启动文件为 `deploy/docker-compose.yml`，compose 默认读取 `deploy/.env`，本地 workspace / 本地 Docker Desktop K8s / 云端生产 K8s 的差异全部写入该 `.env`（`ENV` 决定应用逻辑并按同名加载 `runtime/micro_config/microapp_config_{ENV}.py`；生产值参考 `deploy/.env.prd` 模板）；相关变量示例见 `deploy/.env.example`：

- **Workspace 沙箱**：`WORKSPACE_ENABLED=true`、`WORKSPACE_BASEDIR`、`WORKSPACE_BACKEND`、`WORKSPACE_ISOLATION=session`。
  - 生产默认 `WORKSPACE_BACKEND=k8s`，使用 K8s Pod 沙箱隔离（沿用原平台方案，经适配层接入 `agentscope` 的 K8sWorkspace/K8sWorkspaceManager，不改 SDK whl）；需配置 `ADP_K8S_KUBECONFIG`（可选 `ADP_K8S_NAMESPACE`、`IMAGE`、`IMAGE_PULL_POLICY`、`RESOURCES_*`、`STORAGE_CLASS`、`STORAGE_SIZE`、`DELETE_PVC_ON_CLOSE`、`TTL`、`SWEEP_INTERVAL`、`EXTRA_PIP`）。缺失 kubeconfig 时启动校验告警，`ENV=prd` 拒绝启动。
  - 本地无集群联调使用 `WORKSPACE_BACKEND=local`（无容器隔离，仅限本地，启动校验会告警；`ENV=prd` 拒绝）。
  - 生产 K8s 部署参考原平台 `Docker-agentscope/内网部署指南.md`：在部署服务器按 `deploy/.env.prd` 模板填写 `deploy/.env`（`ENV=prd`、kubeconfig 路径、沙箱镜像、StorageClass 与资源规格；OceanBase 与平台同机随 compose 一起部署，platform 硬依赖 OceanBase healthcheck；如需调整 Docker 内部网段/容器地址可在 `.env` 中设置 `ADP_DOCKER_SUBNET`/`ADP_DOCKER_GATEWAY`/`OCEANBASE_IP`），构建沙箱镜像 `docker build -f deploy/k8s/Dockerfile.workspace -t <registry>/agentscope-k8s-workspace:latest .` 并推送私有仓库，部署服务器执行 `docker compose -f deploy/docker-compose.yml up -d` 即可一键启动平台与依赖，无需改代码。本地 Docker Desktop Kubernetes 联调脚本与 kubeconfig 放在 `deploy/k8s/local/` 和 `deploy/k8s/kubeconfig/`（已 gitignore，不提交）。原平台共享 PVC 模式（`SharedPvcK8sWorkspaceManager`）尚未移植到本平台适配层。
  - 后续切换 SDK 原生 OpenTrek 方案只需移除适配并改 `WORKSPACE_BACKEND=opentrek_http` 及相关配置。
  - 内置 `_agent-creator` 与 `create_agent_app` 成员默认写入平台 workspace 配置；成员 `workspace=false` 时写入空配置块。
- **文件与产物**：未配置 OSS 时上传落平台本地存储，并由统一文件端口按会话写入 workspace `inputs/`（本地目录或 K8s 沙箱）；产物清单与下载经 `/api/workspace/files` 门面读取 `outputs/`（`opentrek_http` 走 SDK 原生会话文件接口）。配置 `OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET`、`OSS_BUCKET_NAME` 后同时走 SDK 原生多模态上传与 `fetch_attachment_to_sandbox`。
- **技能分层**：
  - 公共技能真源为 SDK `skill_config` + 共享技能目录，由 `runtime/agent_configs/skills/` 种子或 SDK/管理员能力维护；
  - 用户私有技能（上传 `/api/workspace/skill/upload`、工作台创建 `platform_create_skill`、SkillHub 下载 `platform_install_skill`）保存在平台 `platform_skills`（按 `user_id + skill_code` 隔离），绑定关系存 `platform_agent_skills`，不写共享目录与全局 `skill_config`；
  - 私有技能仅对本人且绑定到本人智能体的会话生效（`private_skills` 中间件注入系统提示词），本平台不提供私有技能发布/上架到市场的入口（发布到市场属于 SkillHub 自身能力）；
  - 启用私有技能注入：`app_env` 的 `MIDDLEWARE_MODULES` 包含 `middlewares.private_skills`（仓库默认配置已启用，1.3.5 registry 协议无需 middlewares.yml）。
- **智能体与平台资源 owner 隔离**：平台智能体列表/编辑按 `created_by`（`X-User-ID`，兼容前端百分号编码）归属操作人，审批人 reviewer 例外；对话保持开放；运行期工具从会话上下文识别当前用户，`create_agent_app` 创建成员记录当前用户为 owner。数据报表（监控总览/趋势）、用量统计、编排、知识库、定时任务、凭证与绑定、操作日志、上传记录/下载、平台 MCP 均按 owner 隔离，审批人可查看全量。
- **知识检索**：`FAQ_API_BASE_URL` / `FAQ_PARAMS` 用于 FAQ 检索，`KNOWLEDGE_API_BASE_URL` / `KNOWLEDGE_PARAMS` 用于知识库混合检索；请求为 `REQ_MESSAGE` 表单信封（与 SDK knowledge 契约一致）。平台 `SearchService` 统一封装并由 `platform_knowledge_search` 与知识库检索路由复用，服务不可用时返回明确提示。
- **联网检索**：配置 `ONLINE_SEARCH_API_BASE_URL` 与 `ONLINE_SEARCH_API_TIMEOUT` 后启用 `platform_online_search`；留空时工具返回不可用提示。外部服务契约为 `POST` JSON `{"query": str, "top_k": int}`，响应 `{"results": [{"title": str, "url": str, "snippet": str}]}`。
- **文档与数据分析依赖**：平台镜像对齐原平台 `agentscope` 的 service/storage/workspace/rag 依赖，预装 `fastapi`、`uvicorn`、`apscheduler`、`ag-ui-protocol`、`pdfplumber`、`html2text`、`markitdown[all]`、`pypdf`、`python-docx`、`openpyxl`、`python-pptx`、`xlrd`、`pandas`、`reportlab`、`matplotlib`、`sqlalchemy[asyncio]`、`alembic`、`aiomysql`、`asyncpg`、`redis`、`oss2`、`cryptography`、`aiodocker`、`kubernetes-asyncio`，系统层安装 `ripgrep` 提供 `rg`；SDK 基线 whl 随仓库放在 `wheels/`，全量外网构建从本地安装 SDK，sdk-update 支持内网/外网/本地依赖来源。

## 本地 Mock 服务

默认四服务不启动 Mock；mock 服务只在本地进程启动，不纳入 compose 编排：

```bash
cd /home/zhenggong/BocomADP/deploy/mock
./start.sh                       # 默认 ELLM 9200 + Jiaoxin MCP 8080
MOCK_FAQ_HOST=0.0.0.0 MOCKS="faq guwp" ./start.sh   # 容器后端需让 FAQ 监听 0.0.0.0
./start.sh --all                 # 全部 6 个 mock
```

平台侧 FAQ / ELLM / GUWP 地址通过 `.env.*` 或进程环境变量注入：本地进程用 `127.0.0.1`，平台仍在容器中时用宿主机可达地址（如 `host.docker.internal`）。不启动 mock 时这些地址不可达，FAQ 短路按 fail-open 降级，不影响四服务启动。

详见 `deploy/mock/README.md`。

停止：

```bash
docker compose -f deploy/docker-compose.yml down
```

保留数据卷：

```bash
docker compose -f deploy/docker-compose.yml down -v
```

## 当前状态

已实现：

- SDK manage API 客户端；
- Agent CRUD 与复制服务；
- Skill / Tool 绑定服务；
- 编排映射与 target 校验；
- SDK 配置文件挂载；
- 存量数据迁移脚本；
- FastAPI 平台路由骨架；
- 按 profile 启用的本地 Mock 服务。

能力覆盖三档与逐项取舍见 `openspec/changes/migrate-platform-to-bocomagent/design.md` D12–D18；详细讨论见 `docs/03-迁移开发待讨论事项.md`。
