-- ═══════════════════════════════════════════════════════════════
-- BocomAgent 全量基线 DDL（SDK v1.3.5）
-- 用途：全新环境一次性建库（bocomagent 运行态 + 管理态，42 张表）
-- 位置：deploy/oceanbase/init/02-bocomagent-baseline.sql
-- 执行：先创建 bocomagent 库，再按 01→05 段顺序整体执行；
--       仅 OceanBase MySQL 兼容模式。本地 compose 首次初始化数据卷时
--       自动挂载执行；存量数据卷需清空后重新初始化或手工执行。
-- 注意：HITL pending 后端为 memory/redis（Redis 必配，sql 后端已退役），
--       本文件无 HITL KV/ZSET 表；平台 platform_* 表由 03-bocomadp-platform.sql 预建。
-- ═══════════════════════════════════════════════════════════════

USE bocomagent;

-- ──────────────────────────────────────────────
-- 01 运行态自有表（dao/entities/ + dao/graph_checkpoint.py）
-- ──────────────────────────────────────────────
-- 运行态自有表（dao/entities/，Base 注册）——由 ORM 真源生成，MySQL 方言
-- 注意：启动校验的期望清单来自 Base.metadata；本文件与之保持一致。
--       表结构演进 = 修改实体 + 追加版本链增量 + 重新生成/手工修订本文件


CREATE TABLE IF NOT EXISTS graph_checkpoint_blobs (
	thread_id VARCHAR(150) NOT NULL COMMENT '所属存储链', 
	checkpoint_ns_hash BINARY(16) NOT NULL COMMENT 'UNHEX(MD5(checkpoint_ns))', 
	checkpoint_ns VARCHAR(2000) NOT NULL COMMENT '完整命名空间' DEFAULT '', 
	channel VARCHAR(150) NOT NULL COMMENT '通道名', 
	version VARCHAR(150) NOT NULL COMMENT '通道版本（与 channel_versions 一致）', 
	type VARCHAR(150) NOT NULL COMMENT 'serde 类型标签（不能为空）', 
	`blob_data` LONGBLOB COMMENT '序列化字节；仅 type=''empty'' 可为 NULL', 
	created_at DATETIME(6) NOT NULL COMMENT '写入时间' DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间' DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
	PRIMARY KEY (thread_id, checkpoint_ns_hash, channel, version)
)CHARSET=utf8mb4 COMMENT='LangGraph checkpoint 通道值仓库' COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS graph_checkpoint_writes (
	id BIGINT NOT NULL COMMENT '主键' AUTO_INCREMENT, 
	thread_id VARCHAR(150) NOT NULL COMMENT '所属存储链', 
	checkpoint_ns VARCHAR(2000) NOT NULL COMMENT '完整命名空间' DEFAULT '', 
	checkpoint_ns_hash BINARY(16) NOT NULL COMMENT 'UNHEX(MD5(checkpoint_ns))', 
	checkpoint_id VARCHAR(150) NOT NULL COMMENT '所属 checkpoint', 
	task_id VARCHAR(150) NOT NULL COMMENT '写入任务 ID', 
	task_path VARCHAR(2000) NOT NULL COMMENT '任务路径（Send/嵌套依赖）' DEFAULT '', 
	idx INTEGER NOT NULL COMMENT '批次内序号（特殊通道固定负值）', 
	channel VARCHAR(150) NOT NULL COMMENT '通道名或特殊通道', 
	type VARCHAR(150) NOT NULL COMMENT 'serde 类型标签', 
	`blob_data` LONGBLOB NOT NULL COMMENT '写入值序列化字节', 
	branch_id VARCHAR(64) NOT NULL COMMENT '分支 ID（本期恒 main）' DEFAULT 'main', 
	run_id VARCHAR(64) COMMENT '产生该写入的 run_id', 
	created_at DATETIME(6) NOT NULL COMMENT '创建时间' DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间' DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
	PRIMARY KEY (id),
	UNIQUE KEY UK1_graph_checkpoint_writes (thread_id, checkpoint_ns_hash, checkpoint_id, task_id, idx, branch_id),
	KEY I1_graph_checkpoint_writes (thread_id, task_id),
	KEY I2_graph_checkpoint_writes (thread_id, branch_id, checkpoint_ns_hash, checkpoint_id)
)CHARSET=utf8mb4 COMMENT='LangGraph checkpoint 伴随写入流水' COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS graph_checkpoints (
	id BIGINT NOT NULL COMMENT '主键' AUTO_INCREMENT, 
	thread_id VARCHAR(150) NOT NULL COMMENT '存储链标识（主链/子链/迭代链）', 
	checkpoint_ns VARCHAR(2000) NOT NULL COMMENT '完整 LangGraph 命名空间' DEFAULT '', 
	checkpoint_ns_hash BINARY(16) NOT NULL COMMENT 'UNHEX(MD5(checkpoint_ns))', 
	checkpoint_id VARCHAR(150) NOT NULL COMMENT 'LangGraph checkpoint ID', 
	parent_checkpoint_id VARCHAR(150) COMMENT '父 checkpoint（链头 NULL）', 
	type VARCHAR(150) NOT NULL COMMENT '记录类型（固定 checkpoint）' DEFAULT 'checkpoint', 
	checkpoint JSON NOT NULL COMMENT 'checkpoint JSON（仅基本类型 channel 值）', 
	metadata JSON NOT NULL COMMENT 'checkpoint metadata JSON', 
	graph_id VARCHAR(50) COMMENT 'graph_definitions.id；进程内注册图 NULL', 
	graph_name VARCHAR(100) NOT NULL COMMENT '图名快照' DEFAULT '', 
	run_id VARCHAR(64) COMMENT '产生该 checkpoint 的 run_id', 
	step INTEGER NOT NULL COMMENT '超步序号' DEFAULT 0, 
	branch_id VARCHAR(64) NOT NULL COMMENT '分支 ID（本期恒 main）' DEFAULT 'main', 
	created_at DATETIME(6) NOT NULL COMMENT '创建时间' DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间' DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
	PRIMARY KEY (id),
	UNIQUE KEY UK1_graph_checkpoints (thread_id, checkpoint_ns_hash, checkpoint_id, branch_id),
	KEY I1_graph_checkpoints (checkpoint_id, thread_id),
	KEY I2_graph_checkpoints (thread_id, branch_id, checkpoint_ns_hash, checkpoint_id),
	KEY I3_graph_checkpoints (run_id, thread_id)
)CHARSET=utf8mb4 COMMENT='LangGraph checkpoint 快照' COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS graph_definitions (
	id VARCHAR(50) NOT NULL COMMENT '主键', 
	name VARCHAR(100) NOT NULL COMMENT '图名（agent 字段引用）', 
	description VARCHAR(500) COMMENT '描述', 
	dsl_json MEDIUMTEXT NOT NULL COMMENT '图 DSL（JSON）', 
	status VARCHAR(20) NOT NULL COMMENT 'draft(未发布)/published(已发布)' DEFAULT 'draft', 
	version INTEGER NOT NULL COMMENT '版本号' DEFAULT 1, 
	created_by VARCHAR(64) COMMENT '创建人', 
	updated_by VARCHAR(64) COMMENT '更新人', 
	deleted_flag SMALLINT NOT NULL COMMENT '逻辑删除标记：0=正常 1=已删除' DEFAULT 0, 
	deleted_at DATETIME(6) COMMENT '逻辑删除时间；NULL=未删除', 
	created_at DATETIME(6) NOT NULL COMMENT '创建时间' DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间' DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
	PRIMARY KEY (id),
	UNIQUE KEY UK1_graph_definitions (name),
	KEY I1_graph_definitions (status, updated_at)
)CHARSET=utf8mb4 COMMENT='L2 图定义' COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS graph_event_history (
	id BIGINT NOT NULL COMMENT '主键' AUTO_INCREMENT, 
	thread_id VARCHAR(120) NOT NULL COMMENT '业务 thread_id', 
	branch_id VARCHAR(64) NOT NULL COMMENT '分支 ID（本期恒 main）' DEFAULT 'main', 
	parent_branch_id VARCHAR(64) COMMENT '父分支（本期恒 NULL）', 
	run_id VARCHAR(64) NOT NULL COMMENT '来源 run', 
	run_kind VARCHAR(20) NOT NULL COMMENT 'fresh / resume / retry', 
	run_seq INTEGER NOT NULL COMMENT 'thread 内 run 递增序号' DEFAULT 0, 
	event_seq INTEGER NOT NULL COMMENT '本次 run 规范化事件段内序号（0 起）', 
	event_type VARCHAR(30) NOT NULL COMMENT '事件类型', 
	node_id VARCHAR(120) NOT NULL COMMENT '节点事件 node_id；非节点为空串' DEFAULT '', 
	node_type VARCHAR(50) NOT NULL COMMENT '节点类型；非节点为空串' DEFAULT '', 
	checkpoint_id VARCHAR(150) COMMENT '所属超步边界 checkpoint_id', 
	payload_json JSON NOT NULL COMMENT '完整原始事件对象', 
	created_at DATETIME(6) NOT NULL COMMENT '创建时间' DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间' DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
	PRIMARY KEY (id),
	UNIQUE KEY UK1_graph_event_history (thread_id, run_id, event_seq),
	KEY I1_graph_event_history (thread_id, run_seq, event_seq),
	KEY I2_graph_event_history (thread_id, branch_id, run_seq, event_seq),
	KEY I3_graph_event_history (thread_id, node_id),
	KEY I4_graph_event_history (thread_id, checkpoint_id)
)CHARSET=utf8mb4 COMMENT='图运行全量事件历史（只追加）' COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS graph_events (
	id BIGINT NOT NULL COMMENT '主键' AUTO_INCREMENT, 
	thread_id VARCHAR(120) NOT NULL COMMENT '所属图执行 thread', 
	run_id VARCHAR(64) NOT NULL COMMENT '来源 run ID', 
	run_kind VARCHAR(20) NOT NULL COMMENT '来源 run 类型：fresh / resume / retry', 
	slot_kind VARCHAR(20) NOT NULL COMMENT '回放槽位：start / node / interrupt / terminal', 
	slot_order INTEGER NOT NULL COMMENT '时间线槽位顺序；节点保持首次出现序', 
	occurrence_order INTEGER NOT NULL COMMENT '同节点循环执行组序号，0 表示非循环/无组概念' DEFAULT 0, 
	item_order INTEGER NOT NULL COMMENT '同一执行组内事件顺序，如 NODE_START=0 / NODE_END=1；非节点事件为 0' DEFAULT 0, 
	event_seq INTEGER NOT NULL COMMENT '来源 run 事件段内原始序号，0 起', 
	event_type VARCHAR(30) NOT NULL COMMENT '事件类型：GRAPH_START / NODE_START / NODE_END / NODE_INTERRUPT / 终态', 
	node_id VARCHAR(120) NOT NULL COMMENT '节点事件 node_id；非节点事件为空串' DEFAULT '', 
	node_type VARCHAR(50) NOT NULL COMMENT '节点类型；非节点事件为空串' DEFAULT '', 
	payload_json JSON NOT NULL COMMENT '完整原始事件对象，保证事件结构不丢失', 
	created_at DATETIME(6) NOT NULL COMMENT '创建时间' DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间' DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
	PRIMARY KEY (id),
	UNIQUE KEY UK1_graph_events (thread_id, slot_order, occurrence_order, item_order),
	KEY I1_graph_events (thread_id, node_id),
	KEY I2_graph_events (thread_id, run_id, event_seq)
)CHARSET=utf8mb4 COMMENT='图运行最终回放状态' COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS graph_runs (
	id VARCHAR(50) NOT NULL COMMENT '主键（uuid hex）', 
	run_id VARCHAR(64) NOT NULL COMMENT '运行 ID（一律服务端生成）', 
	thread_id VARCHAR(120) NOT NULL COMMENT '所属 thread', 
	graph_id VARCHAR(50) COMMENT '图 id（graph_definitions.id；进程内注册图 NULL）', 
	graph_name VARCHAR(100) NOT NULL COMMENT '图名快照（发起时刻，改名不回写）', 
	user_id VARCHAR(50) NOT NULL COMMENT '发起人（冗余，审计）', 
	kind VARCHAR(20) NOT NULL COMMENT '动作：fresh / resume / retry', 
	branch_id VARCHAR(64) NOT NULL COMMENT '分支 ID（本期恒 main）' DEFAULT 'main', 
	parent_branch_id VARCHAR(64) COMMENT '父分支（本期恒 NULL）', 
	run_seq INTEGER NOT NULL COMMENT 'thread 内 run 递增序号' DEFAULT 0, 
	fork_from_checkpoint_id VARCHAR(150) COMMENT '分叉基点 checkpoint（本期恒 NULL）', 
	resume_payload JSON COMMENT '恢复请求审计（按 interrupt_id 键控的原始载荷）', 
	status VARCHAR(20) NOT NULL COMMENT 'running / completed / failed / cancelled / suspended', 
	error TEXT COMMENT 'describe_exception 结果', 
	final_checkpoint_id VARCHAR(150) COMMENT '出口 checkpoint（落库后写引用）', 
	cost_ms INTEGER COMMENT '耗时毫秒', 
	finished_at DATETIME(6) COMMENT '出口时刻（发起时刻 = created_at）', 
	created_at DATETIME(6) NOT NULL COMMENT '发起时刻（起点 INSERT 即写）' DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间' DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
	PRIMARY KEY (id),
	UNIQUE KEY UK1_graph_runs (run_id),
	KEY I1_graph_runs (thread_id, created_at),
	KEY I2_graph_runs (user_id, created_at),
	KEY I3_graph_runs (graph_id, created_at),
	KEY I4_graph_runs (thread_id, branch_id, run_seq)
)CHARSET=utf8mb4 COMMENT='图运行请求台账' COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS graph_threads (
	id VARCHAR(50) NOT NULL COMMENT '主键（uuid hex）', 
	thread_id VARCHAR(120) NOT NULL COMMENT '业务主键（服务端权威生成并回传）', 
	graph_id VARCHAR(50) COMMENT '绑定 graph_definitions.id（稳定锚点）；进程内注册图 NULL', 
	graph_name VARCHAR(100) NOT NULL COMMENT '图名快照（发起时刻，改名不回写）', 
	user_id VARCHAR(50) NOT NULL COMMENT '归属用户（GUWP userCode）', 
	kind VARCHAR(20) NOT NULL COMMENT '来源：execute / debug / node / tool', 
	status VARCHAR(20) NOT NULL COMMENT 'running / suspended / completed / failed / cancelled', 
	cancel_requested BOOL NOT NULL COMMENT '取消意图标记（跨实例取消）' DEFAULT 0, 
	lease_expires_at DATETIME(6) COMMENT '占用租约到期时刻（执行钩子续租）', 
	title VARCHAR(200) NOT NULL COMMENT '展示名（默认图名+时间，可编辑）', 
	pending_interrupts JSON COMMENT '挂起摘要 [{interruptId, nodeId, nodeType, kind, prompt, toolName, toolInput, tools, iteration}]（驼峰，与 events.py pending_interrupt_summary 落库一致）', 
	input_snapshot JSON COMMENT '首跑 variables/input；node 调试记 {node_id, node_type, inputs}', 
	graph_dsl_hash VARCHAR(64) COMMENT '首跑时图 DSL 内容指纹（sha256，剔除 name/description/position），图内容变更后拒绝旧 thread 续跑', 
	workspace_config VARCHAR(64) COMMENT '沙箱配置摘要（backend/manager/template/isolation），跨实例 resume 稳定性校验；非空 = 该次运行有沙箱通路', 
	deleted_flag SMALLINT NOT NULL COMMENT '逻辑删除标记：0=正常 1=已删除' DEFAULT 0, 
	deleted_at DATETIME(6) COMMENT '逻辑删除时间；NULL=未删除', 
	created_at DATETIME(6) NOT NULL COMMENT '创建时间' DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间' DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
	PRIMARY KEY (id),
	UNIQUE KEY UK1_graph_threads (thread_id),
	KEY I1_graph_threads (user_id, updated_at),
	KEY I2_graph_threads (status, updated_at),
	KEY I3_graph_threads (graph_id, updated_at),
	KEY I4_graph_threads (user_id, deleted_flag, updated_at)
)CHARSET=utf8mb4 COMMENT='图执行会话（运行/调试记录）' COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS sessions (
	id VARCHAR(50) NOT NULL, 
	user_id VARCHAR(50) NOT NULL, 
	title VARCHAR(200) NOT NULL, 
	agent_code VARCHAR(100), 
	status SMALLINT NOT NULL DEFAULT 1 COMMENT '状态：1=正常 0=已删除',
	created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6), 
	PRIMARY KEY (id),
	KEY I1_sessions (user_id, status, updated_at)
);

CREATE TABLE IF NOT EXISTS webhook_config (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	app_id VARCHAR(64) NOT NULL, 
	hook_point VARCHAR(64) NOT NULL, 
	agent_name VARCHAR(64) NOT NULL, 
	callback_url VARCHAR(512) NOT NULL, 
	secret VARCHAR(512), 
	failure_policy VARCHAR(16) NOT NULL, 
	timeout_ms INTEGER NOT NULL, 
	run_mode VARCHAR(8) NOT NULL, 
	enabled BOOL NOT NULL, 
	description VARCHAR(256), 
	last_test_result VARCHAR(32), 
	last_test_time DATETIME, 
	sort_order INTEGER NOT NULL, 
	created_by VARCHAR(64), 
	create_time DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6), 
	updated_by VARCHAR(64), 
	update_time DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6), 
	is_delete BOOL NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS messages (
	id VARCHAR(50) NOT NULL, 
	session_id VARCHAR(50) NOT NULL, 
	`role` VARCHAR(20) NOT NULL, 
	content TEXT NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6), 
	PRIMARY KEY (id), 
	UNIQUE KEY UK1_messages (session_id, idempotency_key), 
	FOREIGN KEY(session_id) REFERENCES sessions (id) ON DELETE CASCADE
);

-- ──────────────────────────────────────────────
-- 02 配置表（dao/entities/config_models.py，manage 共享契约）
-- ──────────────────────────────────────────────
-- 配置表（dao/config_models.py，manage 与运行态共享契约）——MySQL 方言
-- 由 Core Table 真源生成；运行态对这些表严格只读（除 tool_config 回灌）


CREATE TABLE IF NOT EXISTS agent_config (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	app_id VARCHAR(100) NOT NULL DEFAULT 'default', 
	agent_code VARCHAR(100) NOT NULL, 
	agent_id VARCHAR(64) NOT NULL, 
	agent_name VARCHAR(100) NOT NULL DEFAULT '', 
	agent_type VARCHAR(50) NOT NULL DEFAULT 'NORMAL', 
	description TEXT, 
	model_name VARCHAR(100), 
	scene_code VARCHAR(100), 
	system_prompt TEXT, 
	local_tools TEXT, 
	config_json TEXT, 
	hitl TEXT, 
	status INTEGER NOT NULL DEFAULT '0', 
	version VARCHAR(50) NOT NULL DEFAULT '1.0.0', 
	is_default INTEGER NOT NULL DEFAULT '0', 
	sort_order INTEGER NOT NULL DEFAULT '0', 
	created_time DATETIME DEFAULT (now()), 
	created_by VARCHAR(50) NOT NULL DEFAULT 'admin', 
	updated_time DATETIME DEFAULT (now()), 
	updated_by VARCHAR(50) NOT NULL DEFAULT 'admin', 
	is_deleted INTEGER NOT NULL DEFAULT '0', 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_agent UNIQUE (app_id, agent_code), 
	UNIQUE (agent_id)
);

CREATE TABLE IF NOT EXISTS agent_skill (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	agent_id BIGINT NOT NULL, 
	skill_code VARCHAR(100) NOT NULL, 
	skill_name VARCHAR(100) NOT NULL DEFAULT '', 
	sort_order INTEGER NOT NULL DEFAULT '0', 
	created_time DATETIME DEFAULT (now()), 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_agent_skill UNIQUE (agent_id, skill_code)
);

CREATE TABLE IF NOT EXISTS agent_tool (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	agent_id BIGINT NOT NULL, 
	tool_code VARCHAR(100) NOT NULL, 
	tool_name VARCHAR(100) NOT NULL DEFAULT '', 
	sort_order INTEGER NOT NULL DEFAULT '0', 
	tool_filter VARCHAR(2000), 
	created_time DATETIME DEFAULT (now()), 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_agent_tool UNIQUE (agent_id, tool_code)
);

CREATE TABLE IF NOT EXISTS skill_config (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	app_id VARCHAR(100) NOT NULL DEFAULT 'default', 
	skill_code VARCHAR(100) NOT NULL, 
	skill_name VARCHAR(100) NOT NULL DEFAULT '', 
	description TEXT, 
	source VARCHAR(50) NOT NULL DEFAULT 'config-file', 
	status SMALLINT NOT NULL DEFAULT '0', 
	version VARCHAR(50) NOT NULL DEFAULT '1.0.0', 
	tools JSON, 
	resources JSON, 
	content TEXT, 
	skill_dir VARCHAR(200), 
	local_tools TEXT, 
	created_time DATETIME DEFAULT (now()), 
	created_by VARCHAR(50), 
	updated_time DATETIME DEFAULT (now()), 
	updated_by VARCHAR(50), 
	oss_url VARCHAR(500), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_skill UNIQUE (app_id, skill_code)
);

CREATE TABLE IF NOT EXISTS skill_definition (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	app_id VARCHAR(100) NOT NULL DEFAULT 'default', 
	skill_code VARCHAR(100) NOT NULL, 
	name VARCHAR(200) NOT NULL DEFAULT '', 
	description TEXT, 
	dimensions TEXT, 
	mcp_tools TEXT, 
	local_tools TEXT, 
	sort_order INTEGER NOT NULL DEFAULT '0', 
	created_time DATETIME DEFAULT (now()), 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_skill_definition UNIQUE (app_id, skill_code)
);

CREATE TABLE IF NOT EXISTS tool_config (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	app_id VARCHAR(100) NOT NULL DEFAULT 'default', 
	tool_code VARCHAR(100) NOT NULL, 
	tool_name VARCHAR(100) NOT NULL DEFAULT '', 
	tool_type VARCHAR(50) NOT NULL, 
	description TEXT, 
	status SMALLINT NOT NULL DEFAULT '1', 
	sort_order INTEGER NOT NULL DEFAULT '0', 
	tool_config TEXT, 
	version VARCHAR(50) NOT NULL DEFAULT '1.0.0', 
	created_by VARCHAR(50), 
	created_time DATETIME DEFAULT (now()), 
	updated_by VARCHAR(50), 
	updated_time DATETIME DEFAULT (now()), 
	deleted SMALLINT NOT NULL DEFAULT '0', 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_tool UNIQUE (app_id, tool_code)
);

CREATE TABLE IF NOT EXISTS tool_display_name (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	tool_code VARCHAR(200) NOT NULL, 
	display_name VARCHAR(200) NOT NULL DEFAULT '', 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_tool_display_name UNIQUE (tool_code)
);

CREATE TABLE IF NOT EXISTS intent_node (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	intent_type VARCHAR(200) NOT NULL, 
	intent_name VARCHAR(200) NOT NULL DEFAULT '', 
	category VARCHAR(100) NOT NULL DEFAULT '', 
	description TEXT, 
	parent_code VARCHAR(200), 
	level INTEGER NOT NULL DEFAULT '1', 
	typical_questions TEXT, 
	pattern_type VARCHAR(100), 
	sub_agent_names TEXT, 
	max_rounds INTEGER, 
	status INTEGER NOT NULL DEFAULT '1', 
	sort_order INTEGER NOT NULL DEFAULT '0', 
	created_time DATETIME DEFAULT (now()), 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_intent_node UNIQUE (intent_type)
);

CREATE TABLE IF NOT EXISTS intent_skill_mapping (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	intent_type VARCHAR(200) NOT NULL, 
	skills TEXT, 
	agent VARCHAR(200), 
	strategy_priority TEXT, 
	sort_order INTEGER NOT NULL DEFAULT '0', 
	created_time DATETIME DEFAULT (now()), 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_intent_skill_mapping UNIQUE (intent_type)
);

CREATE TABLE IF NOT EXISTS semantic_correction_rule (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	rule_type VARCHAR(50) NOT NULL, 
	source_term VARCHAR(200) NOT NULL, 
	target_term VARCHAR(200) NOT NULL DEFAULT '', 
	created_time DATETIME DEFAULT (now()), 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_semantic_rule UNIQUE (rule_type, source_term)
);

CREATE TABLE IF NOT EXISTS term_normalization_rule (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	category VARCHAR(50) NOT NULL, 
	user_term VARCHAR(200) NOT NULL, 
	standard_term TEXT, 
	context_required INTEGER NOT NULL DEFAULT '0', 
	created_time DATETIME DEFAULT (now()), 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_term_rule UNIQUE (category, user_term)
);

CREATE TABLE IF NOT EXISTS rewrite_entity_config (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	config_type VARCHAR(50) NOT NULL, 
	config_name VARCHAR(200) NOT NULL DEFAULT '', 
	enabled INTEGER NOT NULL DEFAULT '1', 
	model_name VARCHAR(200), 
	prompt TEXT, 
	ext_config TEXT, 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_rewrite_entity UNIQUE (config_type)
);

CREATE TABLE IF NOT EXISTS intent_recognition_config (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	prompt TEXT, 
	model_name VARCHAR(200), 
	confidence_threshold decimal(3,2) NOT NULL DEFAULT '0', 
	top_k INTEGER NOT NULL DEFAULT '0', 
	top_p decimal(3,2) NOT NULL DEFAULT '0', 
	enabled INTEGER NOT NULL DEFAULT '1', 
	intent_tree_enabled INTEGER NOT NULL DEFAULT '1', 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS hitl_policy_config (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	version VARCHAR(50), 
	unknown_tools VARCHAR(50) NOT NULL DEFAULT 'ask', 
	default_timeout_secs INTEGER, 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS hitl_policy_rule (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	match_expr VARCHAR(200) NOT NULL, 
	action VARCHAR(50) NOT NULL DEFAULT 'ask', 
	risk VARCHAR(50), 
	timeout_secs INTEGER, 
	bypass_immune INTEGER NOT NULL DEFAULT '0', 
	reason TEXT, 
	sort_order INTEGER NOT NULL DEFAULT '0', 
	created_time DATETIME DEFAULT (now()), 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS routing_strategy_config (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	strategy_type VARCHAR(50) NOT NULL, 
	enabled INTEGER NOT NULL DEFAULT '0', 
	created_time DATETIME DEFAULT (now()), 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_routing_strategy_config UNIQUE (strategy_type)
);

CREATE TABLE IF NOT EXISTS routing_strategy_rule (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	intent_type VARCHAR(200) NOT NULL, 
	intent_name VARCHAR(200) NOT NULL DEFAULT '', 
	prompt TEXT, 
	created_time DATETIME DEFAULT (now()), 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_routing_strategy_rule UNIQUE (intent_type)
);

CREATE TABLE IF NOT EXISTS model_item (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	app_id VARCHAR(100) NOT NULL DEFAULT 'default', 
	name VARCHAR(200) NOT NULL, 
	label VARCHAR(200), 
	status VARCHAR(20) NOT NULL DEFAULT 'active', 
	context_size INTEGER, 
	output_size INTEGER, 
	inject_think_tag INTEGER NOT NULL DEFAULT '0', 
	sort_order INTEGER NOT NULL DEFAULT '0', 
	created_time DATETIME DEFAULT (now()), 
	created_by VARCHAR(50) NOT NULL DEFAULT 'admin', 
	updated_time DATETIME DEFAULT (now()), 
	updated_by VARCHAR(50) NOT NULL DEFAULT 'admin', 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_model_item UNIQUE (app_id, name)
);

CREATE TABLE IF NOT EXISTS remote_expose (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	agent_code VARCHAR(100) NOT NULL, 
	display_name VARCHAR(100) NOT NULL DEFAULT '', 
	pattern_type VARCHAR(50) NOT NULL DEFAULT 'SINGLE_AGENT', 
	allow_hitl_bypass SMALLINT NOT NULL DEFAULT '0', 
	sort_order INTEGER NOT NULL DEFAULT '0', 
	created_time DATETIME DEFAULT (now()), 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_remote_expose UNIQUE (agent_code)
);

CREATE TABLE IF NOT EXISTS config_version (
	app_id VARCHAR(64) NOT NULL DEFAULT 'default', 
	version BIGINT NOT NULL DEFAULT '0', 
	updated_at DATETIME NOT NULL DEFAULT (now()), 
	PRIMARY KEY (app_id)
);

CREATE TABLE IF NOT EXISTS card_render_config (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	card_type VARCHAR(100) NOT NULL, 
	category VARCHAR(30) NOT NULL DEFAULT 'GENERAL', 
	schema_json TEXT, 
	trigger_rule TEXT, 
	fallback_card_type VARCHAR(50) NOT NULL DEFAULT 'text_card', 
	render_template TEXT, 
	created_time DATETIME DEFAULT (now()), 
	updated_time DATETIME DEFAULT (now()), 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_card_render_config UNIQUE (card_type)
);

CREATE TABLE IF NOT EXISTS agent_concurrency_config (
	id BIGINT NOT NULL AUTO_INCREMENT, 
	app_id VARCHAR(100) NOT NULL DEFAULT 'default', 
	agent_code VARCHAR(100) NOT NULL, 
	agent_name VARCHAR(100) NOT NULL DEFAULT '', 
	max_running INTEGER NOT NULL DEFAULT '10', 
	created_time DATETIME DEFAULT (now()), 
	created_by VARCHAR(50) NOT NULL DEFAULT 'admin', 
	updated_time DATETIME DEFAULT (now()), 
	updated_by VARCHAR(50) NOT NULL DEFAULT 'admin', 
	PRIMARY KEY (id), 
	CONSTRAINT uq_manage_agent_concurrency UNIQUE (app_id, agent_code)
);
-- ──────────────────────────────────────────────
-- 03 HITL 确认审计表（hitl_confirm_audit；真源 = dao/hitl_audit_dao.py 的 ddl()）
-- ──────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS hitl_confirm_audit (
	id INTEGER NOT NULL AUTO_INCREMENT, 
	confirmation_id VARCHAR(36) NOT NULL, 
	session_id VARCHAR(191) NOT NULL, 
	user_id VARCHAR(191) NOT NULL, 
	agent_code VARCHAR(191), 
	tool_name VARCHAR(191) NOT NULL, 
	input_digest CHAR(64) NOT NULL, 
	input_keys JSON, 
	risk_level VARCHAR(32), 
	decision VARCHAR(32) NOT NULL, 
	source VARCHAR(32) NOT NULL, 
	latency_ms INTEGER, 
	created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6), 
	PRIMARY KEY (id)
)ENGINE=InnoDB CHARSET=utf8mb4 COMMENT='HITL 人工确认审计（只存入参摘要，不存原值）' COLLATE utf8mb4_unicode_ci;

-- ──────────────────────────────────────────────
-- 04 记忆状态表（dao/entities/memory.py）
-- ──────────────────────────────────────────────
-- 记忆状态表（表实体已归位 dao/entities/memory.py，由启动期校验）——MySQL 方言


CREATE TABLE IF NOT EXISTS memory_agent_callers (
	agent_id VARCHAR(255) NOT NULL COMMENT '智能体 ID', 
	caller VARCHAR(255) NOT NULL COMMENT '注册返回值', 
	agent_plat INTEGER NOT NULL COMMENT '注册时的平台标识', 
	created_at DATETIME(6) NOT NULL COMMENT '创建时间' DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间' DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6), 
	PRIMARY KEY (agent_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COMMENT='智能体记忆平台注册记录' COLLATE utf8mb4_general_ci;

CREATE TABLE IF NOT EXISTS memory_session_states (
	session_id VARCHAR(50) NOT NULL COMMENT '会话 ID', 
	agent_id VARCHAR(255) NOT NULL COMMENT '智能体 ID', 
	user_id VARCHAR(255) NOT NULL COMMENT '用户 ID', 
	turns INTEGER NOT NULL COMMENT '未提取轮数（= 提取窗口大小）', 
	pending SMALLINT NOT NULL COMMENT '是否有待提取内容', 
	last_active_at DATETIME(6) NOT NULL COMMENT '最近活跃时间', 
	created_at DATETIME(6) NOT NULL COMMENT '创建时间' DEFAULT CURRENT_TIMESTAMP(6), 
	updated_at DATETIME(6) NOT NULL COMMENT '更新时间' DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6), 
	PRIMARY KEY (session_id, agent_id),
	KEY I1_memory_session_states (pending, last_active_at),
	KEY I2_memory_session_states (agent_id, session_id)
)ENGINE=InnoDB CHARSET=utf8mb4 COMMENT='会话记忆提取状态' COLLATE utf8mb4_general_ci;

-- ──────────────────────────────────────────────
-- 05 消息文件记录 + 框架侧运行埋点指标表（对齐 dao 真源）
-- ──────────────────────────────────────────────
-- 助手消息改动的文件记录（dao/entities/message_file.py）
CREATE TABLE IF NOT EXISTS message_files (
	id VARCHAR(50) NOT NULL COMMENT '主键',
	message_id VARCHAR(50) NOT NULL COMMENT '所属 assistant 消息 ID',
	session_id VARCHAR(50) NOT NULL COMMENT '所属会话 ID',
	file_key VARCHAR(512) NOT NULL COMMENT '文件身份键：oss:{key} / artifact:{doc_id} / workspace:{key}',
	name VARCHAR(255) NOT NULL DEFAULT '' COMMENT '展示文件名',
	object_key VARCHAR(1024) NULL COMMENT 'OSS 对象 key 或沙箱产物路径',
	action VARCHAR(20) NOT NULL DEFAULT 'created' COMMENT 'created / modified / deleted',
	source VARCHAR(30) NOT NULL DEFAULT 'oss' COMMENT 'oss / doc_version / workspace',
	size BIGINT NOT NULL DEFAULT 0 COMMENT '文件大小（字节）',
	view_path VARCHAR(1024) NULL COMMENT 'view 代理地址',
	download_url VARCHAR(1024) NULL COMMENT '下载地址',
	created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '创建时间',
	updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
	PRIMARY KEY (id),
	UNIQUE KEY UK1_message_files (message_id, file_key),
	KEY I1_message_files (session_id, message_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='助手消息改动的文件记录';

-- ── 框架侧运行埋点指标表（dao/metric.py；对齐 docs/设计文档/运行埋点/智能体运行埋点指标表重构DDL.md）──
-- ---------------------------------------------------------------------------
-- 智能体运行埋点指标表（重构后 5 张）：metric_turn / metric_turn_agent /
-- metric_llm_call / metric_tool_call / metric_skill_call
-- ---------------------------------------------------------------------------

-- 1) 轮次主表：一轮对话一行，保留轮级汇总，供 KPI 直查
CREATE TABLE IF NOT EXISTS `metric_turn` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT COMMENT '主键',
  `session_id` varchar(64) COLLATE utf8mb4_general_ci NOT NULL COMMENT '会话 ID',
  `message_id` varchar(64) COLLATE utf8mb4_general_ci NOT NULL COMMENT 'assistant 消息 ID（业务唯一键）',
  `user_id` varchar(64) COLLATE utf8mb4_general_ci NOT NULL DEFAULT '' COMMENT '用户 ID',
  `orgCode` varchar(64) COLLATE utf8mb4_general_ci DEFAULT NULL COMMENT '机构编码',
  `branchCode` varchar(64) COLLATE utf8mb4_general_ci DEFAULT NULL COMMENT '分支机构编码',
  `status` varchar(16) COLLATE utf8mb4_general_ci NOT NULL DEFAULT 'success' COMMENT 'success / failed',
  `error_code` varchar(64) COLLATE utf8mb4_general_ci DEFAULT NULL COMMENT '异常码',
  `error_stage` varchar(32) COLLATE utf8mb4_general_ci NOT NULL DEFAULT '' COMMENT '异常阶段 llm/tool/skill/hitl/framework',
  `error_msg` varchar(512) COLLATE utf8mb4_general_ci DEFAULT NULL COMMENT '异常摘要',
  `first_token_ms` int unsigned DEFAULT NULL COMMENT '首 token 延迟（ms）',
  `total_ms` int unsigned NOT NULL DEFAULT 0 COMMENT '本轮墙钟总耗时（ms，不含 HITL 等待）',
  `hitl_wait_ms` int unsigned NOT NULL DEFAULT 0 COMMENT 'HITL 确认等待累计（ms）',
  `input_tokens` bigint unsigned NOT NULL DEFAULT 0 COMMENT '本轮输入 token',
  `output_tokens` bigint unsigned NOT NULL DEFAULT 0 COMMENT '本轮输出 token',
  `cache_input_tokens` bigint unsigned NOT NULL DEFAULT 0 COMMENT '本轮缓存输入 token',
  `token_total` bigint unsigned NOT NULL DEFAULT 0 COMMENT '本轮 token 总量',
  `llm_call_count` int unsigned NOT NULL DEFAULT 0 COMMENT '本轮智能体 LLM 调用次数（不含辅助阶段，可由 metric_llm_call 复核）',
  `skill_call_count` int unsigned NOT NULL DEFAULT 0 COMMENT '本轮 skill 调用次数（可由明细表复核）',
  `tool_call_count` int unsigned NOT NULL DEFAULT 0 COMMENT '本轮工具调用次数（可由明细表复核）',
  `tool_denied_count` int unsigned NOT NULL DEFAULT 0 COMMENT '本轮被拒工具/技能调用次数',
  `timing` json DEFAULT NULL COMMENT '整轮耗时快照（schemaVersion 2）',
  `created_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '本轮完成时间',
  `updated_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `UK1_metric_turn` (`message_id`),
  KEY `I1_metric_turn` (`session_id`,`created_at`),
  KEY `I2_metric_turn` (`orgCode`,`branchCode`,`created_at`),
  KEY `I3_metric_turn` (`status`,`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='智能体轮次指标主表';

-- 2) 轮次 × 智能体归属表：身份/角色 + 预聚合耗时/次数/token/状态
CREATE TABLE IF NOT EXISTS `metric_turn_agent` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT COMMENT '主键',
  `session_id` varchar(64) COLLATE utf8mb4_general_ci NOT NULL COMMENT '会话 ID',
  `message_id` varchar(64) COLLATE utf8mb4_general_ci NOT NULL COMMENT 'assistant 消息 ID',
  `agent_code` varchar(128) COLLATE utf8mb4_general_ci NOT NULL COMMENT '智能体编码',
  `agent_name` varchar(256) COLLATE utf8mb4_general_ci DEFAULT NULL COMMENT '智能体名称',
  `agent_role` varchar(16) COLLATE utf8mb4_general_ci NOT NULL DEFAULT 'participant' COMMENT 'primary / executor / participant',
  `status` varchar(16) COLLATE utf8mb4_general_ci NOT NULL DEFAULT 'success' COMMENT '该智能体本轮状态 success / failed',
  `error_stage` varchar(32) COLLATE utf8mb4_general_ci NOT NULL DEFAULT '' COMMENT '该智能体异常阶段 llm/tool/skill/hitl/framework',
  `total_ms` int unsigned NOT NULL DEFAULT 0 COMMENT '该智能体本轮执行总耗时（ms，不含 HITL 等待）',
  `llm_ms` int unsigned NOT NULL DEFAULT 0 COMMENT '该智能体模型调用耗时（ms）',
  `tool_ms` int unsigned NOT NULL DEFAULT 0 COMMENT '该智能体工具调用耗时（ms）',
  `skill_ms` int unsigned NOT NULL DEFAULT 0 COMMENT '该智能体技能调用耗时（ms）',
  `llm_call_count` int unsigned NOT NULL DEFAULT 0 COMMENT '该智能体 LLM 调用次数',
  `tool_call_count` int unsigned NOT NULL DEFAULT 0 COMMENT '该智能体工具调用次数',
  `skill_call_count` int unsigned NOT NULL DEFAULT 0 COMMENT '该智能体技能调用次数',
  `input_tokens` bigint unsigned NOT NULL DEFAULT 0 COMMENT '该智能体输入 token',
  `output_tokens` bigint unsigned NOT NULL DEFAULT 0 COMMENT '该智能体输出 token',
  `cache_input_tokens` bigint unsigned NOT NULL DEFAULT 0 COMMENT '该智能体缓存输入 token',
  `token_total` bigint unsigned NOT NULL DEFAULT 0 COMMENT '该智能体 token 总量',
  `first_token_ms` int unsigned DEFAULT NULL COMMENT '该智能体首 token 延迟（ms，无 LLM 调用时为 NULL）',
  `created_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '记录写入时间',
  `updated_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `UK1_metric_turn_agent` (`message_id`,`agent_code`),
  KEY `I1_metric_turn_agent` (`session_id`,`created_at`),
  KEY `I2_metric_turn_agent` (`agent_code`,`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='智能体轮次×智能体归属表';

-- 3) LLM 调用明细表（含辅助阶段：call_scope='phase'，agent_code=''、agent_name=NULL）
CREATE TABLE IF NOT EXISTS `metric_llm_call` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT COMMENT '主键',
  `session_id` varchar(64) COLLATE utf8mb4_general_ci NOT NULL COMMENT '会话 ID',
  `message_id` varchar(64) COLLATE utf8mb4_general_ci NOT NULL COMMENT 'assistant 消息 ID',
  `seq` int unsigned NOT NULL DEFAULT 0 COMMENT '本轮内全局调用序号',
  `agent_code` varchar(128) COLLATE utf8mb4_general_ci NOT NULL DEFAULT '' COMMENT '调用方智能体编码（辅助阶段为空）',
  `agent_name` varchar(256) COLLATE utf8mb4_general_ci DEFAULT NULL COMMENT '调用方智能体名称',
  `call_scope` varchar(16) COLLATE utf8mb4_general_ci NOT NULL DEFAULT 'agent' COMMENT 'agent / phase（辅助 LLM，无 Agent 归属）',
  `model_name` varchar(256) COLLATE utf8mb4_general_ci NOT NULL DEFAULT '' COMMENT '模型名；phase 行为阶段串（如 intent_classification:deepseek）',
  `call_id` varchar(64) COLLATE utf8mb4_general_ci DEFAULT NULL COMMENT 'LLM callId',
  `input_content` text COLLATE utf8mb4_general_ci COMMENT '调用输入内容（落库前须脱敏/截断）',
  `output_content` text COLLATE utf8mb4_general_ci COMMENT '调用输出内容（落库前须脱敏/截断）',
  `is_stream` tinyint(1) NOT NULL DEFAULT 0 COMMENT '是否流式调用 0/1',
  `start_ms` int unsigned NOT NULL DEFAULT 0 COMMENT '调用开始时刻（相对轮起点 ms）',
  `duration_ms` int unsigned NOT NULL DEFAULT 0 COMMENT '本次调用耗时（ms）',
  `first_token_ms` int unsigned DEFAULT NULL COMMENT '本次首 token 延迟（ms）',
  `input_tokens` bigint unsigned NOT NULL DEFAULT 0 COMMENT '本次输入 token',
  `output_tokens` bigint unsigned NOT NULL DEFAULT 0 COMMENT '本次输出 token',
  `cache_input_tokens` bigint unsigned NOT NULL DEFAULT 0 COMMENT '本次缓存输入 token',
  `token_total` bigint unsigned NOT NULL DEFAULT 0 COMMENT '本次调用 token 总量',
  `status` varchar(16) COLLATE utf8mb4_general_ci NOT NULL DEFAULT 'success' COMMENT 'success / failed / denied / interrupted',
  `created_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '记录写入时间',
  `updated_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `UK1_metric_llm_call` (`message_id`,`seq`),
  KEY `I1_metric_llm_call` (`session_id`,`created_at`),
  KEY `I2_metric_llm_call` (`agent_code`,`created_at`),
  KEY `I3_metric_llm_call` (`model_name`,`created_at`),
  KEY `I4_metric_llm_call` (`status`,`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='LLM 调用明细指标表';

-- 4) 工具调用明细表
CREATE TABLE IF NOT EXISTS `metric_tool_call` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT COMMENT '主键',
  `session_id` varchar(64) COLLATE utf8mb4_general_ci NOT NULL COMMENT '会话 ID',
  `message_id` varchar(64) COLLATE utf8mb4_general_ci NOT NULL COMMENT 'assistant 消息 ID',
  `seq` int unsigned NOT NULL DEFAULT 0 COMMENT '本轮内全局调用序号',
  `agent_code` varchar(128) COLLATE utf8mb4_general_ci NOT NULL DEFAULT '' COMMENT '调用方智能体编码',
  `agent_name` varchar(256) COLLATE utf8mb4_general_ci DEFAULT NULL COMMENT '调用方智能体名称',
  `tool_name` varchar(256) COLLATE utf8mb4_general_ci NOT NULL DEFAULT '' COMMENT '工具名',
  `tool_call_id` varchar(64) COLLATE utf8mb4_general_ci DEFAULT NULL COMMENT '工具 toolCallId',
  `input_content` text COLLATE utf8mb4_general_ci COMMENT '工具入参内容（落库前须脱敏/截断）',
  `output_content` text COLLATE utf8mb4_general_ci COMMENT '工具出参内容（落库前须脱敏/截断）',
  `start_ms` int unsigned NOT NULL DEFAULT 0 COMMENT '调用开始时刻（相对轮起点 ms）',
  `duration_ms` int unsigned NOT NULL DEFAULT 0 COMMENT '本次调用耗时（ms）',
  `status` varchar(16) COLLATE utf8mb4_general_ci NOT NULL DEFAULT 'success' COMMENT 'success / failed / denied / interrupted',
  `created_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '记录写入时间',
  `updated_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `UK1_metric_tool_call` (`message_id`,`seq`),
  KEY `I1_metric_tool_call` (`session_id`,`created_at`),
  KEY `I2_metric_tool_call` (`agent_code`,`created_at`),
  KEY `I3_metric_tool_call` (`tool_name`,`created_at`),
  KEY `I4_metric_tool_call` (`status`,`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='工具调用明细指标表';

-- 5) 技能调用明细表
CREATE TABLE IF NOT EXISTS `metric_skill_call` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT COMMENT '主键',
  `session_id` varchar(64) COLLATE utf8mb4_general_ci NOT NULL COMMENT '会话 ID',
  `message_id` varchar(64) COLLATE utf8mb4_general_ci NOT NULL COMMENT 'assistant 消息 ID',
  `seq` int unsigned NOT NULL DEFAULT 0 COMMENT '本轮内全局调用序号',
  `agent_code` varchar(128) COLLATE utf8mb4_general_ci NOT NULL DEFAULT '' COMMENT '调用方智能体编码',
  `agent_name` varchar(256) COLLATE utf8mb4_general_ci DEFAULT NULL COMMENT '调用方智能体名称',
  `skill_name` varchar(256) COLLATE utf8mb4_general_ci NOT NULL DEFAULT '' COMMENT '技能名',
  `skill_kind` varchar(32) COLLATE utf8mb4_general_ci NOT NULL DEFAULT '' COMMENT 'script / load_skill',
  `tool_call_id` varchar(64) COLLATE utf8mb4_general_ci DEFAULT NULL COMMENT '承载技能的 toolCallId',
  `input_content` text COLLATE utf8mb4_general_ci COMMENT '技能入参内容（落库前须脱敏/截断）',
  `output_content` text COLLATE utf8mb4_general_ci COMMENT '技能出参内容（落库前须脱敏/截断）',
  `start_ms` int unsigned NOT NULL DEFAULT 0 COMMENT '调用开始时刻（相对轮起点 ms）',
  `duration_ms` int unsigned NOT NULL DEFAULT 0 COMMENT '本次调用耗时（ms）',
  `status` varchar(16) COLLATE utf8mb4_general_ci NOT NULL DEFAULT 'success' COMMENT 'success / failed / denied / interrupted',
  `created_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) COMMENT '记录写入时间',
  `updated_at` datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6) COMMENT '更新时间',
  PRIMARY KEY (`id`),
  UNIQUE KEY `UK1_metric_skill_call` (`message_id`,`seq`),
  KEY `I1_metric_skill_call` (`session_id`,`created_at`),
  KEY `I2_metric_skill_call` (`agent_code`,`created_at`),
  KEY `I3_metric_skill_call` (`skill_name`,`created_at`),
  KEY `I4_metric_skill_call` (`status`,`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci COMMENT='技能调用明细指标表';
