-- BocomADP 平台侧产品化能力表（迁移自原平台 agentscope app）
-- 统一结构：id / created_at / updated_at + 提升列 + payload JSON
-- 复用 OB_MYSQL_* 运行态同一 MySQL 实例，不侵入 SDK 6 张管理态表。

-- 凭证
CREATE TABLE IF NOT EXISTS platform_credentials (
    id          VARCHAR(255) NOT NULL,
    user_id     VARCHAR(255) NOT NULL,
    created_at  DATETIME(6)  NOT NULL,
    updated_at  DATETIME(6)  NOT NULL,
    payload     JSON         NOT NULL,
    PRIMARY KEY (id),
    KEY ix_pc_user (user_id),
    KEY ix_pc_created (created_at),
    KEY ix_pc_updated (updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 知识库
CREATE TABLE IF NOT EXISTS platform_knowledge_bases (
    id          VARCHAR(255) NOT NULL,
    user_id     VARCHAR(255) NOT NULL,
    created_at  DATETIME(6)  NOT NULL,
    updated_at  DATETIME(6)  NOT NULL,
    payload     JSON         NOT NULL,
    PRIMARY KEY (id),
    KEY ix_pkb_user (user_id),
    KEY ix_pkb_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 知识库文档
CREATE TABLE IF NOT EXISTS platform_knowledge_documents (
    id                  VARCHAR(255) NOT NULL,
    user_id             VARCHAR(255) NOT NULL,
    knowledge_base_id   VARCHAR(255) NOT NULL,
    status              VARCHAR(16)  NOT NULL DEFAULT 'pending',
    processing_node     VARCHAR(128) NULL,
    lease_expires_at    DATETIME(6)  NULL,
    created_at          DATETIME(6)  NOT NULL,
    updated_at          DATETIME(6)  NOT NULL,
    payload             JSON         NOT NULL,
    PRIMARY KEY (id),
    KEY ix_pkd_user_kb (user_id, knowledge_base_id),
    KEY ix_pkd_status_lease (status, lease_expires_at),
    KEY ix_pkd_kb (knowledge_base_id),
    KEY ix_pkd_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- MCP library
CREATE TABLE IF NOT EXISTS platform_mcps (
    id          VARCHAR(255) NOT NULL,
    user_id     VARCHAR(255) NOT NULL,
    name        VARCHAR(255) NOT NULL,
    created_at  DATETIME(6)  NOT NULL,
    updated_at  DATETIME(6)  NOT NULL,
    payload     JSON         NOT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_pmcp_user_name (user_id, name),
    KEY ix_pmcp_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 技能 library
CREATE TABLE IF NOT EXISTS platform_skills (
    id          VARCHAR(255) NOT NULL,
    user_id     VARCHAR(255) NOT NULL,
    name        VARCHAR(255) NOT NULL,
    created_at  DATETIME(6)  NOT NULL,
    updated_at  DATETIME(6)  NOT NULL,
    payload     JSON         NOT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_pskill_user_name (user_id, name),
    KEY ix_pskill_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 定时任务
CREATE TABLE IF NOT EXISTS platform_schedules (
    id          VARCHAR(255) NOT NULL,
    user_id     VARCHAR(255) NOT NULL,
    agent_code  VARCHAR(255) NOT NULL,
    created_at  DATETIME(6)  NOT NULL,
    updated_at  DATETIME(6)  NOT NULL,
    payload     JSON         NOT NULL,
    PRIMARY KEY (id),
    KEY ix_psched_user (user_id),
    KEY ix_psched_agent (agent_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Hub 卡片快照（本地卡片目录，替代外部 GitHub/ClawHub）
CREATE TABLE IF NOT EXISTS platform_hub_cards (
    id          VARCHAR(255) NOT NULL,
    hub_id      VARCHAR(100) NOT NULL,
    card_type   VARCHAR(16)  NOT NULL COMMENT 'mcp|skill',
    created_at  DATETIME(6)  NOT NULL,
    updated_at  DATETIME(6)  NOT NULL,
    payload     JSON         NOT NULL,
    PRIMARY KEY (id),
    KEY ix_phub_type (hub_id, card_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 操作日志
CREATE TABLE IF NOT EXISTS platform_operation_logs (
    id          VARCHAR(255) NOT NULL,
    user_id     VARCHAR(255) NOT NULL,
    agent_code  VARCHAR(255) NULL,
    action      VARCHAR(100) NOT NULL,
    created_at  DATETIME(6)  NOT NULL,
    payload     JSON         NOT NULL,
    PRIMARY KEY (id),
    KEY ix_pol_user (user_id),
    KEY ix_pol_agent (agent_code),
    KEY ix_pol_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Agent 与凭证绑定关系（独立于凭证本体，凭证可复用）
CREATE TABLE IF NOT EXISTS platform_agent_credentials (
    id            VARCHAR(255) NOT NULL,
    user_id       VARCHAR(255) NOT NULL,
    agent_code  VARCHAR(255) NOT NULL,
    credential_id VARCHAR(255) NOT NULL,
    created_at    DATETIME(6)  NOT NULL,
    payload       JSON         NOT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_pac_agent_cred (agent_code, credential_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Agent 与私有技能绑定关系（私有技能存 platform_skills，按 user_id 隔离）
CREATE TABLE IF NOT EXISTS platform_agent_skills (
    id          VARCHAR(255) NOT NULL,
    user_id     VARCHAR(255) NOT NULL,
    agent_code  VARCHAR(255) NOT NULL,
    skill_code  VARCHAR(255) NOT NULL,
    created_at  DATETIME(6)  NOT NULL,
    updated_at  DATETIME(6)  NOT NULL,
    payload     JSON         NOT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_pas_agent_skill (agent_code, skill_code),
    KEY ix_pas_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 编排归属关系（SDK intent_node 无 created_by 列，平台按 intent_type 记录 owner）
CREATE TABLE IF NOT EXISTS platform_orchestration_owners (
    id            VARCHAR(255) NOT NULL,
    user_id       VARCHAR(255) NOT NULL,
    intent_type   VARCHAR(200) NOT NULL,
    created_at    DATETIME(6)  NOT NULL,
    updated_at    DATETIME(6)  NOT NULL,
    payload       JSON         NOT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_poo_intent (intent_type),
    KEY ix_poo_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
