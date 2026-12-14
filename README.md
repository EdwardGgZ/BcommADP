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
deploy/console/                前端容器 nginx 配置（前端工程在 /home/zhenggong/agent_platform）
deploy/mysql/init/             MySQL 初始化脚本
deploy/mock/                   本地 Mock 服务（按 profile 启用）
Dockerfile                     平台容器镜像
docker-compose.yml             MySQL + Redis + 平台 + 控制台一键启动
wheels/                        whl 制品目录（随仓库提交，版本与 SDK 基线一致）
记录/                          原架构研读记录
```

## 安装

依赖版本已冻结在 `config/sdk-requirements.txt`：

```text
bocomagent==1.3.1
agentscope==2.0.11
```

制品来源：

- 私有源地址由环境变量 `BOCOM_WHEEL_INDEX` 注入；
- `wheels/` 已随仓库提供基线 whl；升级 SDK 时替换对应文件。

## 配置

本地存储基线见 `config/local-storage.env`：

- `CONFIG_SOURCE=database`
- `CONFIG_SEED_FROM_FILES=true`
- MySQL 库名：`bocomagent`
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

不会覆盖 `.env.local`。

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
PYTHONPATH=src python -m unittest discover -s tests -p 'test_bocomadp_*.py' -v
```

## 容器部署

仓库已包含 SDK starter 的运行资产（`runtime/`），不复制整个 SDK 源码；SDK 通过 whl 安装。

- `runtime/agent_configs/`：agents.yml、skills.yml、middlewares.yml、remote_expose.yml 及意图/HITL/技能资产。
- `runtime/middlewares/`、`runtime/plugins/`、`runtime/tools/`、`runtime/models/`：平台侧扩展点。
- `runtime/micro_config/.env.sit`：compose 使用的环境配置，已指向 `mysql` / `redis` 容器。
- `runtime/main.py`：SDK app + 平台管理路由的启动入口。

前后端分离部署（推荐）：

```bash
# 1. wheels/ 已提供 bocomagent-1.3.1 whl，或用 BOCOM_WHEEL_INDEX 指定私有源

# 2. 创建前后端共享网络（只需一次）
docker network create bocomadp-net

# 3. 启动后端：MySQL 8.4.6 + Redis + platform（8012）
cd /home/zhenggong/BocomADP
docker compose up -d --build platform

# 4. 构建前端（agent_platform 独立工程）
cd /home/zhenggong/agent_platform
npm ci --registry=https://registry.npmmirror.com && npm run build

# 5. 启动前端（4001），nginx 反代 /bocom_adp_frontend/api 与 /platform 到本地后端
cd deploy/4001
docker compose -f docker-compose.local.yml up -d --build

# 6. 访问
#    前端 http://<host>:4001/bocom_adp_frontend/
#    后端 http://<host>:8012/api/manage/agents
```

开发态后端 `src/bocomadp` 与 `runtime/` 挂载进容器，改代码后 `docker compose restart platform` 即生效，无需重建镜像。前端 nginx 配置 `deploy/4001/nginx.local.conf` 通过 `nginx -s reload` 生效。

查看日志：

```bash
cd /home/zhenggong/BocomADP && docker compose logs -f platform
cd /home/zhenggong/agent_platform/deploy/4001 && docker compose -f docker-compose.local.yml logs -f
```
```

服务地址：

- 控制台前端：`http://localhost:3000`
- 平台 API：`http://localhost:8012`
- MySQL：`localhost:3306`，库 `bocomagent`
- Redis：`localhost:6379`

控制台前端使用独立工程 `/home/zhenggong/agent_platform`（React + antd，`vite base=/bocom_adp_frontend/`），先在该目录 `npm ci && npm run build` 生成 `dist/`，compose 将其挂载到 nginx 静态根。`deploy/console/nginx.conf` 把 `/bocom_adp_frontend/api/*` 改写为平台 `/api/*` 并反代到 `platform:8012`；改后端地址只需改该文件后 `nginx -s reload`，无需重建镜像。可用 `AGENT_PLATFORM_DIST` 环境变量覆盖 dist 路径。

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
docker compose down
```

保留数据卷：

```bash
docker compose down -v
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
