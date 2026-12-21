"""非生产环境的固定 mock 身份与业务样例。

真源仍是 ``platform_roles`` / ``platform_users`` / 市场与审批表；本模块只在
启动期补种缺失记录，不覆盖管理员手工调整，生产环境直接跳过。
"""
from __future__ import annotations

import logging
from typing import Any

from ..config import PlatformSettings
from . import identity
from .store import get_product_repository, new_id, now_iso

logger = logging.getLogger("bocomadp.mock_data")

# user_code 与 deploy/mock/data/guwp.json 的 userCode 对齐，平台从 guwpToken
# 经 SDK 认证解析出的可信 userCode 与这里保持一致。身份只有管理员/审核员/普通用户：
# 默认 zhenggong 为管理员、lisi 为审核员，其余为普通用户；后续可在权限页调整。
MOCK_IDENTITIES: tuple[dict[str, Any], ...] = (
    {
        "user_code": "zhenggong",
        "login_name": "zhenggong",
        "user_name": "龚政",
        "roles": (identity.ROLE_ADMIN,),
    },
    {
        "user_code": "7654321",
        "login_name": "lisi",
        "user_name": "李四",
        "roles": (identity.ROLE_REVIEWER,),
    },
    {
        "user_code": "7654322",
        "login_name": "wangwu",
        "user_name": "王五",
        "roles": (),
    },
    {
        "user_code": "7654323",
        "login_name": "zhaoliu",
        "user_name": "赵六",
        "roles": (),
    },
    {
        "user_code": "7654324",
        "login_name": "sunqi",
        "user_name": "孙七",
        "roles": (),
    },
)

# 平台业务样例：引用本地 SDK 已存在的 agent_code，不创建 SDK 配置。
_MOCK_MARKET: tuple[dict[str, Any], ...] = (
    {
        "agent_code": "chat_assistant",
        "status": "published",
        "payload": {
            "name": "通用问答助手",
            "description": "已发布的 mock 智能体，用于市场与精品入口验证",
            "applicant": "admin",
            "department": "示例部门",
            "system_name": "示例系统",
            "tag": "示例",
            "tags": ["示例"],
            "publish_description": "本地 mock 样例",
            "featured": False,
        },
    },
    {
        "agent_code": "bull_expert",
        "status": "published",
        "payload": {
            "name": "看多分析助手",
            "description": "已上架平台精品的 mock 智能体",
            "applicant": "admin",
            "department": "示例部门",
            "system_name": "示例系统",
            "tag": "示例",
            "tags": ["示例"],
            "publish_description": "本地 mock 精品样例",
            "featured": True,
        },
    },
    {
        "agent_code": "leave_assistant",
        "status": "reviewing",
        "payload": {
            "name": "请假助手",
            "description": "待审核发布的 mock 智能体",
            "applicant": "lisi",
            "department": "示例部门",
            "system_name": "示例系统",
            "tag": "示例",
            "tags": ["示例"],
            "publish_description": "本地 mock 审核样例",
            "featured": False,
        },
    },
)

_MOCK_REVIEW = {
    "agent_code": "leave_assistant",
    "review_type": "publish",
    "status": "pending",
    "payload": {
        "applicant": "lisi",
        "name": "请假助手",
        "description": "待审核发布的 mock 智能体",
        "department": "示例部门",
        "system_name": "示例系统",
        "tag": "示例",
        "publish_description": "本地 mock 审核样例",
    },
}

_MOCK_CONCURRENCY = {
    "agent_code": "chat_assistant",
    "max_running": 2,
    "max_active_pods": 2,
}


async def ensure_mock_identities() -> int:
    """种入缺失的 mock 身份；返回种入/补齐的身份数。"""
    await identity.ensure_default_roles()
    inserted = 0
    for item in MOCK_IDENTITIES:
        user_code = str(item["user_code"])
        await identity.ensure_user_profile(
            user_code,
            login_name=str(item["login_name"]),
            user_name=str(item["user_name"]),
        )
        before_roles = await identity.user_roles(user_code)
        await identity.ensure_roles_once(user_code, tuple(item["roles"]))
        after_roles = await identity.user_roles(user_code)
        if before_roles != after_roles:
            inserted += 1
    return inserted


async def _seed_missing(domain: str, filters: dict[str, Any], record: dict[str, Any]) -> bool:
    repo = get_product_repository()
    if await repo.list(domain, filters=filters):
        return False
    await repo.insert(domain, record)
    return True


async def ensure_mock_business_data() -> int:
    """种入缺失的市场/审批/并发样例，不覆盖现有记录。"""
    from . import market

    inserted = 0
    repo = get_product_repository()
    for item in _MOCK_MARKET:
        record = {
            "id": new_id(),
            "user_id": "admin",
            "agent_code": item["agent_code"],
            "status": item["status"],
            "payload": item["payload"],
            "created_at": now_iso(),
            "updated_at": now_iso(),
        }
        if await _seed_missing(
            market.MARKET, {"agent_code": item["agent_code"]}, record
        ):
            inserted += 1
    review_record = {
        "id": new_id(),
        "user_id": "lisi",
        "agent_code": _MOCK_REVIEW["agent_code"],
        "review_type": _MOCK_REVIEW["review_type"],
        "status": _MOCK_REVIEW["status"],
        "payload": _MOCK_REVIEW["payload"],
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    if await _seed_missing(
        market.REVIEWS,
        {
            "agent_code": _MOCK_REVIEW["agent_code"],
            "review_type": _MOCK_REVIEW["review_type"],
        },
        review_record,
    ):
        inserted += 1
    current = await repo.list(
        "concurrency_limits",
        filters={"target_code": _MOCK_CONCURRENCY["agent_code"]},
    )
    if not current:
        await repo.insert(
            "concurrency_limits",
            {
                "id": new_id(),
                "user_id": "admin",
                "target_type": "agent",
                "target_code": _MOCK_CONCURRENCY["agent_code"],
                "payload": {
                    "max_running": _MOCK_CONCURRENCY["max_running"],
                    "max_active_pods": _MOCK_CONCURRENCY["max_active_pods"],
                },
                "created_at": now_iso(),
                "updated_at": now_iso(),
            },
        )
        inserted += 1
    return inserted


async def ensure_mock_data() -> tuple[int, int]:
    """非生产且开关开启时种入 mock 身份与样例。"""
    settings = PlatformSettings.from_env()
    if settings.is_production or not settings.seed_mock_data:
        return 0, 0
    identities = await ensure_mock_identities()
    businesses = await ensure_mock_business_data()
    logger.info(
        "mock data seeded: identities=%s business=%s", identities, businesses
    )
    return identities, businesses
