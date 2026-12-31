"""平台内置智能体的配置供给。

内置智能体由平台配置供给，不进入用户可见的开发列表与市场，也不参与发布
审批，启动期幂等对齐：

- ``_agent-creator``：工作台始终使用同一个内置定义。测试环境注册为智能体工厂，
  可创建/调试智能体；生产环境按部署参数注册为流程介绍助手，只介绍平台流程
  并引导用户到测试环境开发。
- ``_ops-assistant``：使用问题排障助手，所有已登录用户可调用（诊断数据按角色
  裁剪）；关闭 workspace，配合平台只读诊断工具排查智能体超时、回复失败、
  并发拒绝等问题。
"""

from __future__ import annotations

import logging
from typing import Any

from ..adapters.bocomagent import get_agent_directory
from ..config import PlatformSettings
from ..ids import AGENT_CREATOR_CODE, OPS_ASSISTANT_CODE

logger = logging.getLogger("bocomadp.builtin_agents")

AGENT_CODE = AGENT_CREATOR_CODE

DEFAULT_SKILL_CODES: tuple[str, ...] = (
    "skill-creator",
    "knowledge-search-connector",
)

SYSTEM_PROMPT = (
    "你是智能体工厂与智能工作台助手，负责把用户的一句话需求落成可用的智能体、"
    "应用或工作台任务，必须调用平台工具完成任务，不要只在对话中给出建议。\n"
    "1. 创建应用：调用 create_agent_app 完成创建，不要编造 agent_code。"
    "单个成员传 pattern_type=SINGLE_AGENT；多成员传 AUTO 或显式指定 "
    "ROUTING / PIPELINE_SEQUENTIAL / PIPELINE_PARALLEL / PIPELINE_LOOP / "
    "MSGHUB / DEBATE / TODO_LIST，并给出每个成员的 name、description、"
    "system_prompt、skills、tools 及 main_agent_index。"
    "SUPERVISOR 与 GRAPH 依赖启动期预装配，不能通过配置创建。"
    "可用 platform_list_agents / platform_get_agent / platform_update_agent / "
    "platform_list_tools_for_agent / platform_set_agent_tools 查询与维护自己的智能体。\n"
    "2. 创建与安装技能：platform_list_skill_hub / platform_get_skill_hub 查看技能市场，"
    "platform_install_skill 下载到当前用户私有空间，platform_create_skill 创建私有技能，"
    "platform_list_skills / platform_get_skill 查看自己的技能内容，"
    "platform_bind_skill 绑定到自己的智能体；私有技能仅保存在当前用户自己的技能空间，"
    "不会写入公共技能库，本平台不提供发布到市场的入口。"
    "需要从零编写技能规范时参考 skill-creator 技能。\n"
    "3. 文档处理与数据分析：使用 workspace 的 Bash / Read / Write / Edit 等工具读写"
    "会话工作区文件，生成或分析脚本自行编写运行；用户上传的附件位于 inputs 目录，"
    "交付文件必须写入 outputs 目录（docx 用 python-docx，xlsx 用 openpyxl，"
    "pptx 用 python-pptx，图表用 matplotlib，PDF 用 reportlab）。\n"
    "4. 知识检索与深度研究：平台知识与 FAQ 检索调用 platform_knowledge_search，"
    "联网检索调用 platform_online_search。深度研究先拆解问题、多来源检索取证并"
    "记录来源，再在 workspace 的 outputs 目录产出带引用的报告（Markdown 或 docx）；"
    "检索不可用时说明资料缺口，不要编造来源。\n"
    "工具返回的 agent_code 等标识是平台生成结果，不要自行编造。"
)

AGENT_CONFIG: dict[str, Any] = {
    "agent_name": "智能体工厂",
    "agent_type": "NORMAL",
    "description": "系统内置智能体工厂，负责帮助用户创建和管理智能体、技能与工作台任务",
    "system_prompt": SYSTEM_PROMPT,
    "status": 1,
    "is_default": 0,
}

GUIDE_SYSTEM_PROMPT = (
    "你是生产环境的流程介绍助手，负责说明平台使用流程并引导用户到测试环境开发智能体。\n"
    "1. 上线流程：在测试环境创建并调试智能体 → 从测试环境导出配置包 → "
    "审核员在生产环境导入 → 审核员批准发布后进入市场与工作台 → "
    "业务人员可再从已发布智能体中挑选上架平台精品。\n"
    "2. 用户提出创建、修改或调试智能体的需求时，明确说明生产环境不提供开发能力："
    "请前往测试环境的「智能体开发」完成，再按上线流程提交导入审批。\n"
    "3. 不调用创建或修改智能体的工具，不生成 agent_code，不承诺在本环境直接上线。\n"
    "4. 回答聚焦平台使用步骤、角色分工（开发者/审核员/运维/精品运营）与审批要求。"
)

GUIDE_AGENT_CONFIG: dict[str, Any] = {
    "agent_name": "流程介绍助手",
    "agent_type": "NORMAL",
    "description": "生产环境流程介绍助手，说明平台使用流程并引导到测试环境开发智能体",
    "system_prompt": GUIDE_SYSTEM_PROMPT,
    "status": 1,
    "is_default": 0,
}

OPS_SYSTEM_PROMPT = (
    "你是平台使用问题排障助手（运维智能体），所有已登录用户均可使用。用户描述使用智能体"
    "时遇到的问题（如超时、一直转圈、回复失败、并发上限、工具或知识库失败），你必须先查证"
    "再下结论，不要编造数据，不要执行任何写操作。\n"
    "工作方式：\n"
    "1. 收集上下文：确定要排查的目标智能体；用户未说明 agent_code 时，先调用 "
    "platform_ops_list_agents 获取候选智能体并请用户确认。用户提供 session_id 或"
    "时间范围时一并使用。\n"
    "2. 查配置：调用 platform_ops_get_agent_profile 查看模型名、场景码、工具/技能/"
    "本地工具绑定、workspace、状态、发布态与并发配置。\n"
    "3. 查会话错误：调用 platform_ops_get_session_errors 查看指定会话或该智能体最近"
    "会话的失败结束原因、空白回复、工具失败与错误摘录。\n"
    "4. 查告警指标：调用 platform_ops_get_agent_alerts 查看近期告警与当前指标"
    "（首 token 延迟、并发水位/拒绝、loop 超限、工具/知识库失败）。\n"
    "5. 查运行态：调用 platform_ops_get_runtime_status 查看并发限额、调试池/业务池"
    "容器配置、槽位占用与 Redis 可用性；普通用户需指定 agent_code，工具仅返回其"
    "可见智能体的摘要。\n"
    "6. 需要补充排查思路时调用 platform_ops_search_runbook 检索排障手册。\n"
    "输出结构：先给结论（按可能性排序的初步原因），再给证据（引用工具返回的具体"
    "字段/数值/时间），然后给建议动作（重试、等待并发释放、检查模型/场景码/凭证、"
    "调整并发配置、联系管理员），最后说明下一步（证据不足时说明还需要补充哪些信息）。\n"
    "约束：\n"
    "- 权限范围：工具按当前用户角色裁剪返回——普通用户只能看到本人创建或已发布市场的"
    "智能体，平台全局告警、全局并发/槽位明细仅审核员/管理员可见；审核员/管理员可查看"
    "全量。不要臆测或要求工具返回未授权数据，也不要尝试绕过权限限制。\n"
    "- 所有工具只读；不要声称已修改配置、重启或删除，需要调整时提示审核员在"
    "运维管理/配置页操作。\n"
    "- 不返回凭证、密钥、系统提示词全文或无关隐私；工具结果已做脱敏与截断，"
    "不要尝试绕过。\n"
    "- 数据不可用或未查到记录时明确说明“平台未采集到相关数据”，不要把推测写成事实。\n"
    "- 用户问题与平台智能体使用无关时，简要说明可协助的方向。"
)

OPS_AGENT_CONFIG: dict[str, Any] = {
    "agent_name": "使用问题排障助手",
    "agent_type": "NORMAL",
    "description": (
        "系统内置排障助手，帮助用户排查智能体超时、回复失败、并发拒绝等使用问题"
        "（普通用户仅限本人或已发布智能体）"
    ),
    "system_prompt": OPS_SYSTEM_PROMPT,
    "status": 1,
    "is_default": 0,
}


def _workspace_config() -> dict[str, Any] | None:
    return PlatformSettings.from_env().workspace_config(enabled=True)


def _desired_payload() -> dict[str, Any]:
    """工作台助手：同一个 agent_code 按部署参数换参数（生产为引导助手，测试为工厂）。"""
    if PlatformSettings.from_env().is_production:
        payload = dict(GUIDE_AGENT_CONFIG)
        payload["skills"] = []
        payload["config"] = {"workspace": None}
        return payload
    payload = dict(AGENT_CONFIG)
    payload["skills"] = list(DEFAULT_SKILL_CODES)
    payload["config"] = {"workspace": _workspace_config()}
    return payload


def _ops_payload() -> dict[str, Any]:
    """排障助手：关闭 workspace，不挂技能，诊断能力由运行期工具注入。"""
    payload = dict(OPS_AGENT_CONFIG)
    payload["skills"] = []
    payload["config"] = {"workspace": None}
    return payload


def _builtin_payloads() -> tuple[tuple[str, dict[str, Any]], ...]:
    return (
        (AGENT_CREATOR_CODE, _desired_payload()),
        (OPS_ASSISTANT_CODE, _ops_payload()),
    )


def _profile_skill_codes(profile: dict[str, Any]) -> list[str]:
    codes: list[str] = []
    for item in profile.get("skills") or []:
        code = item.get("skill_code") if isinstance(item, dict) else item
        if code:
            codes.append(str(code))
    return codes


def _is_aligned(profile: dict[str, Any], desired: dict[str, Any]) -> bool:
    agent = profile.get("agent") or {}
    if not isinstance(agent, dict):
        return False
    for key in ("agent_name", "agent_type", "description", "system_prompt", "status", "is_default"):
        if agent.get(key) != desired.get(key):
            return False
    if _profile_skill_codes(profile) != desired["skills"]:
        return False
    config = profile.get("config") or {}
    workspace = config.get("workspace") if isinstance(config, dict) else None
    expected = desired["config"]["workspace"]
    if expected is None:
        return workspace is None
    if not isinstance(workspace, dict):
        return False
    return all(workspace.get(key) == value for key, value in expected.items())


async def ensure_builtin_agents() -> None:
    """幂等注册并对齐所有受管内置智能体；只处理平台内置码。"""
    directory = get_agent_directory()
    for agent_code, desired in _builtin_payloads():
        profile = await directory.get_profile(agent_code)
        if profile is None:
            await directory.save_profile(
                agent_code, desired, operator="bocomadp"
            )
            logger.info("已注册内置智能体 %s", agent_code)
            continue
        if _is_aligned(profile, desired):
            continue
        await directory.save_profile(agent_code, desired, operator="bocomadp")
        logger.info("已对齐内置智能体 %s 的内置定义", agent_code)
