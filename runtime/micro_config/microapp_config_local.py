# 本地联调配置：外部服务统一指向 deploy/mock 提供的本地 mock 服务。
# 平台默认运行在 compose 容器内，通过 host.docker.internal 访问宿主机 mock
# （compose extra_hosts 已映射）；mock 需监听 0.0.0.0 或用宿主机可达地址，
# 本机进程运行时可设置同名环境变量覆盖 URL（平台 env > app_env）。
# 若某个服务改用真实地址，直接通过部署参数覆盖对应变量即可。
microapp_config = {
    "system.code": "EUVD",
    "system.microapp.code": "EUVD-DEEPRESEARCH",
    "system.port": "8080",
    "system.env": "LOCAL",
    "system.microapp.type": "MICROAPP",
    "system.microapp.apiVersion": "V-1.0",
    "system.microapp.implVersion": "V-1.0",
    "jumpcloud.regcenter.serverip": "127.0.0.1",
    "jumpcloud.regcenter.port": "8094",
    "jumpcloud.confcenter.serverip": "127.0.0.1",
    "jumpcloud.confcenter.port": "8093",
    "jumpcloud.regcenter.renew.timeMills": "30",
    "jumpcloud.regcenter.renew.retry": "5",
    "jumpcloud.confcenter.configVersion": "V-LOCAL",
    "jumpcloud.regcenter.renew.noRegistry.enabled": "true",
    "logger.level": "DEBUG"
}

_MOCK_HOST = "host.docker.internal"


# ==========================================================================
# app_env：业务 / SDK 配置（扁平 dict，由原 .env.* 迁移而来）
# 经 micro_config.init() 调 register_app_env() 注册进 SDK 的 AppEnvSource；
# 不写 os.environ，优先级：平台 env > app_env > 字段默认值。
# ==========================================================================
app_env = {
    # =============================================================================
    # ① 模型与 LLM
    # -----------------------------------------------------------------------------
    # --- E-LLM / 通用 LLM 接入（本地 mock：9200） ---
    'ELLM_SCENE_CODE': 'P2024146',
    'ELLM_MICRO_APP_ENABLE': 'false',
    'ELLM_API_KEY_URL': f'http://{_MOCK_HOST}:9200/createSceneApiKey.do',
    # 兜底静态 key：动态 key 获取失败时使用
    # ELLM_API_KEY=
    'ELLM_BASE_URL': f'http://{_MOCK_HOST}:9200/v1',
    # 全局兜底模型名（主对话 + 各场景角色模型留空时的兜底）；候选模型见 models/*.yaml
    'ELLM_MODEL': 'DeepSeek-V4-Flash',

    # =============================================================================
    # ② 意图识别总开关（已关闭：平台智能体与编排均为显式调用，不走意图分类）
    # -----------------------------------------------------------------------------
    'ENABLE_INTENT_CLASSIFICATION': 'false',

    # =============================================================================
    # ② 行内记忆
    # -----------------------------------------------------------------------------
    'MEMORY_ENABLED': 'false',
    'MEMORY_ENVIRONMENT': 'local',
    'MEMORY_AGENT_PLAT': '0',
    'MEMORY_IDLE_MINUTES': '10',
    'MEMORY_SWEEP_INTERVAL_SECONDS': '5',
    'MEMORY_MAX_TOKENS': '90000',
    'DEFAULT_MAX_RUNNING': '1000',

    # =============================================================================
    # ② 部署参数驱动的 MCP（euvd-memory / amap）
    # =============================================================================
    # MEMORY_MCP_URL=http://host.docker.internal:8080/mcp
    # MEMORY_MCP_AGENT_KEY=
    # MEMORY_MCP_PROTOCOL_VERSION=2025-03-26
    # MEMORY_MCP_TIMEOUT_SECONDS=30
    # AMAP_API_KEY=

    # =============================================================================
    # ③ 存储（OceanBase（MySQL 模式） / Redis，compose 本地容器）
    # =============================================================================
    'OB_MYSQL_HOST': 'oceanbase',
    'OB_MYSQL_PORT': '2881',
    'OB_MYSQL_DATABASE': 'bocomagent',
    'OB_MYSQL_USER': 'root@test',
    'OB_MYSQL_PASSWORD': 'bocomadp',

    'BOCOMADP_DB_HOST': 'oceanbase',
    'BOCOMADP_DB_PORT': '2881',
    'BOCOMADP_DB_DATABASE': 'bocomadp',
    'BOCOMADP_DB_USER': 'root@test',
    'BOCOMADP_DB_PASSWORD': 'bocomadp',

    'REDIS_HOST': 'redis',
    'REDIS_PORT': '6379',
    # Redis 认证密码由部署参数 deploy/.env 的 REDIS_PASSWORD 统一注入。

    # =============================================================================
    # ④ 工具与中间件
    # =============================================================================
    'CUSTOM_TOOLS_DIR': './tools',
    'MIDDLEWARE_MODULES': 'middlewares.prompt_context,middlewares.private_skills,middlewares.tool_permission,middlewares.tool_call_repair,middlewares.trace_log,middlewares.alert_probe',

    # =============================================================================
    # ⑤ 配置目录
    # =============================================================================
    'MODELS_DIR': './models',

    # =============================================================================
    # ⑥ HITL 人机确认
    # =============================================================================
    'HITL_ENABLED': 'true',

    # =============================================================================
    # ⑦ 日志
    # 级别由 microapp_config["logger.level"] 统一控制
    # =============================================================================

    # =============================================================================
    # ⑧ 外部服务（本地 mock）
    # =============================================================================
    # 技能市场 mock：9090（base_url 需含 EAGP 服务路径前缀）
    'JIAOXIN_SKILLHUB_BASE_URL': f'http://{_MOCK_HOST}:9090/EAGP.EAGP-AGENT.V-1.0',
    'SKILLHUB_LOGIN_NAME': '',
    'SKILLHUB_CHANNEL': 'aioffice',

    # =============================================================================
    # ⑨ Workspace 沙箱与检索
    # =============================================================================
    'WORKSPACE_ENABLED': 'true',
    'WORKSPACE_BASEDIR': '/tmp/finx-workspaces',
    'WORKSPACE_BACKEND': 'k8s',
    'WORKSPACE_ISOLATION': 'session',
    'ONLINE_SEARCH_API_BASE_URL': '',
    'ONLINE_SEARCH_API_TIMEOUT': '15',

    # =============================================================================
    # ⑪ 行内 GUWP 权限查询（登录链路旁路能力，本地 mock：9300）
    # =============================================================================
    'GUWP_MICRO_APP_ENABLE': 'false',
    'GUWP_BASE_URL': f'http://{_MOCK_HOST}:9300',
    'GUWP_TIMEOUT': '30',

    'STREAM_MODE': 'direct',

    # ==================== 知识检索（SDK 全局兜底参数，本地 mock：9400） ====================
    'KNOWLEDGE_ENABLED': 'true',
    'KNOWLEDGE_API_BASE_URL': f'http://{_MOCK_HOST}:9400/searchKnowledgeStandard.do',
    'KNOWLEDGE_SPACE_API_URL': f'http://{_MOCK_HOST}:9400/queryPageKnSpace.do',
    'KNOWLEDGE_PERSONAL_CATEGORY_API_URL': f'http://{_MOCK_HOST}:9400/queryCategorysByPage.do',
    'CROSS_SEARCH_API_URL': f'http://{_MOCK_HOST}:9400/searchKnowledgeStandard.do',
    'KNOWLEDGE_PARAMS': '{"caller":"VD2026000","searchType":"0","textTopN":5,"vectorTopN":5,"qaType":[0,1],"attachFlag":1,"rerankFlag":1,"rerankTopN":5,"rerankRuleCode":"RR0005","vectorMinScore":0.54}',

    # ==================== FAQ 短路（知识服务平台，本地 mock：9400） ====================
    'FAQ_ENABLED': 'true',
    'FAQ_CACHE_ENABLED': 'true',
    'FAQ_API_BASE_URL': f'http://{_MOCK_HOST}:9400/searchKnowledgeStandard.do',
    'FAQ_PARAMS': '{"spaceCodeList": ["SP00000011"], "teamSpaceCodeList": [], "psnlSpaceCodeId": "", "caller": "VD2026000", "textTopN": 5, "vectorTopN": 5, "vectorMinScore": 0.54}',
    'CONFIG_SEED_FROM_FILES': 'true',

    'CONFIG_SOURCE': 'database',
}
