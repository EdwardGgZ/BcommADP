-- 平台管理端数据库初始化（bocomadp）：platform_* 业务表全量基线。
-- 新平台未上生产，直接全量重建；进程启动只校验表存在，不做运行时建表/改表。
-- 本地 compose 首次初始化数据卷时自动执行；存量数据卷需清空后重新初始化或手工执行。
USE bocomadp;

CREATE TABLE IF NOT EXISTS platform_credentials (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_pc_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_knowledge_bases (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_pkb_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_knowledge_documents (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    knowledge_base_id VARCHAR(255) NOT NULL, status VARCHAR(16) NOT NULL DEFAULT 'pending',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_pkd_kb (knowledge_base_id), KEY ix_pkd_status (status)
);
CREATE TABLE IF NOT EXISTS platform_mcps (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL, name VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_pmcp_user_name (user_id, name)
);
CREATE TABLE IF NOT EXISTS platform_skills (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL, name VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_pskill_user_name (user_id, name)
);
CREATE TABLE IF NOT EXISTS platform_agent_skills (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL, agent_code VARCHAR(255) NOT NULL,
    skill_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id),
    UNIQUE KEY uq_pas_agent_skill (agent_code, skill_code),
    KEY ix_pas_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_orchestration_owners (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    intent_type VARCHAR(200) NOT NULL, scene_code VARCHAR(100) NOT NULL DEFAULT 'unscoped',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id),
    UNIQUE KEY uq_poo_intent (intent_type), KEY ix_poo_user (user_id),
    KEY ix_poo_scene (scene_code)
);
CREATE TABLE IF NOT EXISTS platform_schedules (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL, agent_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_psched_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_hub_cards (
    id VARCHAR(255) NOT NULL, hub_id VARCHAR(100) NOT NULL, card_type VARCHAR(16) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_phub_type (hub_id, card_type)
);
CREATE TABLE IF NOT EXISTS platform_operation_logs (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL, agent_code VARCHAR(255),
    action VARCHAR(100) NOT NULL, created_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_pol_created (created_at)
);
CREATE TABLE IF NOT EXISTS platform_agent_credentials (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    agent_code VARCHAR(255) NOT NULL, credential_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, payload JSON NOT NULL,
    PRIMARY KEY (id), UNIQUE KEY uq_pac_agent_cred (agent_code, credential_id)
);
CREATE TABLE IF NOT EXISTS platform_users (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_pu_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_roles (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_prole_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_market_agents (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    agent_code VARCHAR(255) NOT NULL, status VARCHAR(32) NOT NULL DEFAULT 'draft',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_pma_agent (agent_code)
);
CREATE TABLE IF NOT EXISTS platform_market_reviews (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    agent_code VARCHAR(255) NOT NULL, status VARCHAR(32) NOT NULL DEFAULT 'pending',
    review_type VARCHAR(16) NOT NULL DEFAULT 'publish',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_pmr_agent_type (agent_code, review_type)
);
CREATE TABLE IF NOT EXISTS platform_reviewers (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_prev_user (user_id)
);
CREATE TABLE IF NOT EXISTS platform_templates (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_template_categories (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_concurrency_limits (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    target_type VARCHAR(32) NOT NULL DEFAULT 'agent',
    target_code VARCHAR(255) NOT NULL,
    scene_code VARCHAR(100) NOT NULL DEFAULT 'unscoped',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id),
    UNIQUE KEY uq_pcl_target (target_type, target_code),
    KEY ix_pcl_scene (scene_code)
);
CREATE TABLE IF NOT EXISTS platform_concurrency_settings (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_session_targets (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    session_id VARCHAR(255) NOT NULL,
    target_type VARCHAR(32) NOT NULL DEFAULT 'agent',
    target_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id),
    UNIQUE KEY uq_pst_session (session_id)
);
CREATE TABLE IF NOT EXISTS platform_usage_records (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    agent_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), KEY ix_pur_agent (agent_code), KEY ix_pur_created (created_at)
);
CREATE TABLE IF NOT EXISTS platform_uploads (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_system_prompts (
    id VARCHAR(255) NOT NULL, agent_code VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id), UNIQUE KEY uq_psp_agent (agent_code)
);
CREATE TABLE IF NOT EXISTS platform_prompt_templates (
    id VARCHAR(64) NOT NULL, user_id VARCHAR(255) NOT NULL DEFAULT '',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_agent_prompt_bindings (
    id VARCHAR(100) NOT NULL, agent_code VARCHAR(100) NOT NULL,
    user_id VARCHAR(255) NOT NULL DEFAULT '',
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id),
    UNIQUE KEY uq_papb_agent (agent_code)
);
CREATE TABLE IF NOT EXISTS platform_alert_rules (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);
CREATE TABLE IF NOT EXISTS platform_alert_events (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id),
    KEY ix_pae_created (created_at), KEY ix_pae_updated (updated_at)
);
CREATE TABLE IF NOT EXISTS platform_alert_settings (
    id VARCHAR(255) NOT NULL, user_id VARCHAR(255) NOT NULL,
    created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
    payload JSON NOT NULL, PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS platform_agent_identity (
    agent_code   VARCHAR(100) NOT NULL,
    sdk_agent_id VARCHAR(64)  NOT NULL,
    name         VARCHAR(200) NOT NULL DEFAULT '',
    created_at   VARCHAR(32)  NOT NULL,
    updated_at   VARCHAR(32)  NOT NULL,
    PRIMARY KEY (agent_code),
    UNIQUE KEY uq_platform_identity_sdk (sdk_agent_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS platform_scene_binding (
    scene_code  VARCHAR(100) NOT NULL,
    agent_code  VARCHAR(100) NOT NULL,
    version_no  VARCHAR(32)  NOT NULL DEFAULT '',
    updated_at  VARCHAR(32)  NOT NULL,
    PRIMARY KEY (scene_code, agent_code),
    KEY idx_platform_binding_agent (agent_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS platform_agent_version (
    agent_code   VARCHAR(100) NOT NULL,
    version_no   VARCHAR(32)  NOT NULL,
    scene_code   VARCHAR(100) NOT NULL,
    payload_json TEXT         NOT NULL,
    package_json TEXT         NULL,
    published    TINYINT(1)   NOT NULL DEFAULT 0,
    created_at   VARCHAR(32)  NOT NULL,
    PRIMARY KEY (agent_code, version_no),
    KEY idx_platform_version_scene (scene_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
