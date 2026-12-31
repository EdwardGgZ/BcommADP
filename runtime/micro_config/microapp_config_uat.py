# UAT 业务/SDK 配置（原 .env 迁移）；内网 SkillHub 接入按 UAT 环境单独配置。
# app_env 经 micro_config.init() 注册进 SDK AppEnvSource；
# 优先级：平台 env > app_env > 字段默认值。
microapp_config = {
    "system.code": "EUVD",
    "system.microapp.code": "EUVD-DEEPRESEARCH",
    "system.port": "8080",
    "system.env": "UAT",
    "system.microapp.type": "MICROAPP",
    "system.microapp.apiVersion": "V-1.0",
    "system.microapp.implVersion": "V-1.0",
    "jumpcloud.regcenter.serverip": "jcld-chn-slb-hf-1.bocomm.uatc",
    "jumpcloud.regcenter.port": "8094",
    "jumpcloud.confcenter.serverip": "jcld-chn-slb-hf-1.bocomm.uatc",
    "jumpcloud.confcenter.port": "8093",
    "jumpcloud.regcenter.renew.timeMills": "30",
    "jumpcloud.regcenter.renew.retry": "5",
    "jumpcloud.confcenter.configVersion": "V-UAT",
    "jumpcloud.regcenter.renew.noRegistry.enabled": "false",
    "logger.level": "INFO"
}


# ==========================================================================
# app_env：业务 / SDK 配置（扁平 dict，由原 .env.* 迁移而来）
# 经 micro_config.init() 调 register_app_env() 注册进 SDK 的 AppEnvSource；
# 不写 os.environ，优先级：平台 env > app_env > 字段默认值。
# ==========================================================================
app_env = {
    # =============================================================================
    # ① 模型与 LLM
    # -----------------------------------------------------------------------------
    # --- E-LLM / 通用 LLM 接入（生产内网 ELLM 网关） ---
    # 行内平台：动态临时 key（约 25 分钟有效）；ELLM_SCENE_CODE 留空即完全关闭
    'ELLM_SCENE_CODE': 'P2024146',
    'ELLM_MICRO_APP_ENABLE': 'false',
    # ELLM_API_KEY_URL直连通道必填；微应用通道可留空
    'ELLM_API_KEY_URL': 'http://eaip-ellm-1.bocomm.com/ELLM.ELLM-OMSERVICE.V-1.0/createSceneApiKey.do',
    # 兜底静态 key：动态 key 获取失败时使用；接入外部供应商（非行内）时填这里并关闭动态 key
    # ELLM_API_KEY=
    'ELLM_BASE_URL': 'http://eaip-ellm-1.bocomm.com/ELLM.ELLM-ADAPTER.V-1.0/v1',
    # 全局兜底模型名（主对话 + 各场景角色模型留空时的兜底）；候选模型见 models/*.yaml
    'ELLM_MODEL': 'DeepSeek-V4-Flash',
    # 主对话上下文窗口（token）：优先按模型卡 models/*.yaml 的 context_size；
    # 本项仅在无匹配卡片时兜底（默认不配）
    # ELLM_CONTEXT_SIZE=131072

    # =============================================================================
    # ② 意图识别总开关（已关闭：平台智能体与编排均为显式调用，不走意图分类）
    # 关闭后 SDK 意图引擎整体短路；显式 agent / orchestration 直通不受影响
    # -----------------------------------------------------------------------------
    'ENABLE_INTENT_CLASSIFICATION': 'false',

    # =============================================================================
    # ② 行内记忆
    # -----------------------------------------------------------------------------
    'MEMORY_ENABLED': 'false',
    'MEMORY_ENVIRONMENT': 'uat',
    # agent 平台标识（注册/落库/检索都携带；改它等于换记忆分区，旧记忆搜不到）
    'MEMORY_AGENT_PLAT': '0',
    # sweeper：静默阈值（分钟）与扫描间隔（秒）
    'MEMORY_IDLE_MINUTES': '10',
    'MEMORY_SWEEP_INTERVAL_SECONDS': '5',
    # 提取 token 预算（超预算丢弃最旧）
    'MEMORY_MAX_TOKENS': '90000',
    # SDK 1.3.5 原生智能体并发闸机默认 10 路；平台并发由容器配额/session-slot 控制，
    # 抬高默认上限避免额外限流；需要单智能体限流时在 agent_concurrency_config 表配置
    'DEFAULT_MAX_RUNNING': '1000',

    # =============================================================================
    # ② 部署参数驱动的 MCP（euvd-memory / amap）
    # 两项均配置时启动期生成 euvd-memory MCP；guwp-token 由 SDK 请求期动态注入
    # -----------------------------------------------------------------------------
    # MEMORY_MCP_URL=http://12.244.131.228/EAGP.EAGP-AGENT.V-1.0/mcp?packageKey=30e3ab352e0243f4acd4b681177fe576
    # MEMORY_MCP_AGENT_KEY=
    # MEMORY_MCP_PROTOCOL_VERSION=2025-03-26
    # MEMORY_MCP_TIMEOUT_SECONDS=30
    # AMAP_API_KEY=
    # =============================================================================
    # ③ 存储（OceanBase（MySQL 模式） / Redis）
    # -----------------------------------------------------------------------------
    # --- OceanBase（MySQL 模式；运行态主库：users/sessions/messages/scene_config/webhook_config）--
    # 测试环境：连接 compose 的 OceanBase 服务（端口 2881）；表由 deploy/oceanbase/init/ DDL 预建，进程只校验不建表
    'OB_MYSQL_HOST': 'oceanbase',
    'OB_MYSQL_PORT': '2881',
    'OB_MYSQL_DATABASE': 'bocomagent',
    'OB_MYSQL_USER': 'root@test',
    'OB_MYSQL_PASSWORD': 'bocomadp',

    # --- 平台管理端存储（platform_* 表；平台自有库与变量）---
    'BOCOMADP_DB_HOST': 'oceanbase',
    'BOCOMADP_DB_PORT': '2881',
    'BOCOMADP_DB_DATABASE': 'bocomadp',
    'BOCOMADP_DB_USER': 'root@test',
    'BOCOMADP_DB_PASSWORD': 'bocomadp',

    # --- Redis（短期记忆/意图缓存/配置热更新；）
    'REDIS_HOST': 'redis',
    'REDIS_PORT': '6379',
    # Redis 认证密码由部署参数 deploy/.env 的 REDIS_PASSWORD 统一注入
    # （compose 同时配置 redis --requirepass 与 platform 环境变量），不在本文件重复声明。

    # REDIS_MODE=standalone                 # standalone / sentinel
    # 哨兵模式（REDIS_MODE=sentinel 时生效，此时 HOST/PORT 被忽略）：
    # REDIS_SENTINEL_NODES=10.0.0.1:26379,10.0.0.2:26379
    # REDIS_SENTINEL_MASTER_NAME=mymaster
    # REDIS_SENTINEL_PASSWORD=

    # =============================================================================
    # ④ 工具
    # -----------------------------------------------------------------------------
    # 自定义工具地址
    'CUSTOM_TOOLS_DIR': './tools',

    # =============================================================================
    # ④.5 自定义中间件（starter 侧件）
    # -----------------------------------------------------------------------------
    # 注册通道：逗号分隔的模块路径，装配顺序即声明顺序（参数内化在各件 _DEFAULTS）
    # 新增件时在本行追加一段，不新增变量名
    'MIDDLEWARE_MODULES': 'middlewares.prompt_context,middlewares.private_skills,middlewares.tool_permission,middlewares.tool_call_repair,middlewares.trace_log,middlewares.alert_probe',

    # =============================================================================
    # ⑤ 配置目录（一般不用配）
    # -----------------------------------------------------------------------------
    # BAGENT_CONFIG_DIR：Agent 配置目录的路径——agents.yml（Agent 定义）、
    # skills.yml / skills/（技能）、intents/（意图）等配置全部从这里加载。
    # 默认自动指向 bocom-starter/agent_configs，一般不用配；把配置放到
    # 其他位置时才需要改（相对路径按启动目录解析），示例：
    # BAGENT_CONFIG_DIR=agent_configs
    # MODELS_DIR：模型卡目录（*.yaml，folder 名任意；database 模式灌库也读它）。
    # 相对路径按启动目录解析；默认 ./models（相对启动目录 = starter/src/models）。
    # 改路径/改名字直接改本值：
    'MODELS_DIR': './models',

    # =============================================================================
    # ⑥ HITL 人机确认
    # -----------------------------------------------------------------------------
    'HITL_ENABLED': 'true',
    # 业务自定义策略文件（可选）：默认取 agent_configs/hitl/hitl-policy.yaml
    # （宿主根优先、缺失回落 SDK 默认根，再缺失走内置 default-policy.yaml）；
    # 仅当需要改用其他路径时才取消注释
    # HITL_POLICY_FILE=./agent_configs/hitl/hitl-policy.yaml
    # ↑ 相对启动目录解析；开发形态（源码树运行）按实际 agent_configs 位置调整或留空
    # 权限模式：default（按策略）/ bypass（应急，仅保留显式 deny/ask）
    # HITL_PERMISSION_MODE=default
    # 待确认单存储：默认 memory（单副本；多副本下 GET /hitl/pending 可能查空）；
    # 多副本切 redis 时自动复用上方 REDIS_HOST/PORT/DB/密码，不用重复配置；
    # HITL_STORE=redis
    # 超时（10~86400 秒，默认 300）与超时结论（deny / allow，生产必须 deny）
    # HITL_TIMEOUT_SECS=300
    # HITL_ON_TIMEOUT=deny

    # =============================================================================
    # ⑦ 日志
    # -----------------------------------------------------------------------------
    # 级别由 microapp_config["logger.level"] 统一控制（sit=DEBUG / uat=INFO / prd=WARNING），
    # 不再通过 app_env 的 LOG_LEVEL 配置
    # 目录：biz-observability.json 的落盘位置（JSON 格式，100MB × 10 份滚动），
    # 默认自动选择（源码 → bocom-agentscope/logs，whl → bocom-starter/logs）：
    # LOG_DIR=D:/logs/bocom-agentscope

    # =============================================================================
    # ⑧ 外部服务
    # -----------------------------------------------------------------------------
    # 技能市场地址（内网 UAT）
    'JIAOXIN_SKILLHUB_BASE_URL': 'http://12.244.103.74/EAGP.EAGP-BOCOMSKILL.V-1.0',
    # 技能市场登录账号：平台按当前用户 OA 逐请求透传 X-Skill-Login-Name；
    # 此处仅作 SDK 后台同步等无请求上下文场景的回落账号。
    'SKILLHUB_LOGIN_NAME': 'zhangy_1798',
    # 技能市场的登录渠道
    'SKILLHUB_CHANNEL': 'aioffice',

    # OSS_ACCESS_KEY_ID=                          # 未配置时文件上传回退 Java 后端转发
    # OSS_ACCESS_KEY_SECRET=
    # OSS_BUCKET_NAME=

    # =============================================================================
    # ⑨ Workspace 沙箱与检索
    # -----------------------------------------------------------------------------
    # 全局开关：与 Agent 配置 config_json.workspace.enabled 同时为 true 才启用
    'WORKSPACE_ENABLED': 'true',
    'WORKSPACE_BASEDIR': '/tmp/finx-workspaces',
    # 生产使用 K8s 沙箱隔离（参考原平台）；后续切换 SDK opentrek_http 只改配置
    'WORKSPACE_BACKEND': 'k8s',
    'WORKSPACE_ISOLATION': 'session',
    # K8s 沙箱配置（ADP_K8S_ 前缀）
    # ADP_K8S_KUBECONFIG=/path/to/kubeconfig
    # ADP_K8S_NAMESPACE=agentscope
    # ADP_K8S_IMAGE=python:3.11-slim
    # ADP_K8S_IMAGE_PULL_POLICY=IfNotPresent
    # ADP_K8S_RESOURCES_CPU_REQUEST=500m
    # ADP_K8S_RESOURCES_CPU_LIMIT=500m
    # ADP_K8S_RESOURCES_MEM_REQUEST=1Gi
    # ADP_K8S_RESOURCES_MEM_LIMIT=1Gi
    # ADP_K8S_STORAGE_CLASS=
    # ADP_K8S_STORAGE_SIZE=10Gi
    # ADP_K8S_DELETE_PVC_ON_CLOSE=false
    # ADP_K8S_TTL=1800
    # ADP_K8S_SWEEP_INTERVAL=300
    # 外部联网检索服务（platform_online_search）；留空时工具返回不可用提示
    'ONLINE_SEARCH_API_BASE_URL': '',
    'ONLINE_SEARCH_API_TIMEOUT': '15',

    # =============================================================================
    # ⑪ 行内 GUWP 权限查询（登录链路旁路能力）
    # -----------------------------------------------------------------------------
    # 微应用通道开关：true=微应用优先（不可用回落直连）；false=只走直连
    # （不加载微应用 SDK，SDK 缺失/加载失败也不影响直连，更不会因此报错）
    'GUWP_MICRO_APP_ENABLE': 'true',
    # GUWP_MICRO_APP_ENABLE为false时，GUWP_BASE_URL必填
    #否则GUWP通道整体不启用，认证链路无法解析身份，带凭证请求统一 503
    'GUWP_BASE_URL': '',
    'GUWP_TIMEOUT': '30',

    # direct = 现状（POST 直接返回 SSE，行为不变）；redis = 事件写 Redis Stream，
    'STREAM_MODE': 'direct',

    # ==================== 知识检索（SDK 全局兜底参数） ====================
    'KNOWLEDGE_ENABLED': 'true',
    'KNOWLEDGE_API_BASE_URL': 'http://12.244.113.82/EUVD.EUVD-ADAPTER.V-1.0/searchKnowledgeStandard.do',
    'KNOWLEDGE_SPACE_API_URL': 'http://12.244.113.82/EUVD.EUVD-OPENAPI.V-1.0/queryPageKnSpace.do',
    'KNOWLEDGE_PERSONAL_CATEGORY_API_URL': 'http://12.244.113.82/EUVD.EUVD-OPENAPI.V-1.0/queryCategorysByPage.do',
    'CROSS_SEARCH_API_URL': 'http://12.244.113.82/EUVD.EUVD-ADAPTER.V-1.0/searchKnowledgeStandard.do',
    'KNOWLEDGE_PARAMS': '{"caller":"VD2026000","searchType":"0","textTopN":5,"vectorTopN":5,"qaType":[0,1],"attachFlag":1,"rerankFlag":1,"rerankTopN":5,"rerankRuleCode":"RR0005","vectorMinScore":0.54}',

    # ==================== FAQ 短路（知识服务平台） ====================
    'FAQ_ENABLED': 'true',
    # faq结果redis缓存开关
    'FAQ_CACHE_ENABLED': 'true',
    'FAQ_API_BASE_URL': 'http://12.244.113.82/EUVD.EUVD-ADAPTER.V-1.0/searchKnowledgeStandard.do',
    # 检索参数（JSON 对象）
    'FAQ_PARAMS': '{"spaceCodeList": ["SP00000011"], "teamSpaceCodeList": [], "psnlSpaceCodeId": "", "caller": "VD2026000", "textTopN": 5, "vectorTopN": 5, "vectorMinScore": 0.54}',
    # database 模式下启动期是否用 agent_configs 文件资产给配置表补缺灌库：
    # 只补库里缺失的业务键（已有行不动，含管理台改过的配置与运行态注册的工具），
    # 首次切库/空库时保证管理台页面与运行态不为空；false = 只建表不灌库。
    'CONFIG_SEED_FROM_FILES': 'true',

    # 会话标题生成：留空使用框架内置默认标题提示词
    # SESSION_TITLE_PROMPT=
    # SESSION_TITLE_TIMEOUT=15

    # 会话标题自定义生成器文件路径,不要加尾缀，以模块名导入，如果不自定义会话标题生成器，则使用框架自带的生成器
    # SESSION_TITLE_PROVIDER_FILE=plugins.title_provider_example
    'CONFIG_SOURCE': 'database',
}
