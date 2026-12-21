"""智能体 owner 访问控制。

平台对智能体的列表与编辑按 owner 隔离：``created_by`` 记录创建者
（由平台从可信 GUWP 身份取得），只有 owner 或审批人
（reviewer 角色）可以查看详情与修改配置；对话侧保持开放，由运行态
自行解析智能体。
"""

from __future__ import annotations

from typing import Any

from .identity import current_user, is_reviewer


class OwnershipError(PermissionError):
    """调用人不是资源 owner 且无管理员例外。"""

    def __init__(
        self,
        resource: str,
        code: str = "",
        status_code: int = 403,
    ) -> None:
        suffix = f": {code}" if code else ""
        super().__init__(f"当前用户无权访问或修改{resource}{suffix}")
        self.status_code = status_code


def agent_owner(agent: dict[str, Any]) -> str:
    return str(agent.get("created_by") or "").strip()


async def has_full_access(operator: str) -> bool:
    """审批人/管理员（admin 隐含 reviewer）具备跨 owner 全量视角；运维/精选不含此例外。"""
    return await is_reviewer(operator)


async def visible_owner(operator: str) -> str | None:
    """返回列表/报表的可见 owner 范围：审批人/管理员全量，否则本人。"""
    return None if await has_full_access(operator) else operator


async def request_scope(request: Any) -> tuple[str, bool]:
    """返回 ``(operator, all_access)``；审批人/管理员 all_access=True。"""
    operator = current_user(request)
    return operator, await has_full_access(operator)


async def visible_owner_for_request(request: Any) -> str | None:
    operator, all_access = await request_scope(request)
    return None if all_access else operator


def record_owner(record: dict[str, Any] | None) -> str:
    if not isinstance(record, dict):
        return ""
    return str(record.get("user_id") or record.get("created_by") or "").strip()


def owner_filters(owner: str | None, **extra: Any) -> dict[str, Any] | None:
    """构造列表查询过滤条件：普通用户强制叠加 ``user_id=本人``。

    ``owner`` 为 ``None`` 表示审批人全量视角，仅保留调用方显式筛选条件。
    """
    filters = {
        key: value
        for key, value in extra.items()
        if value not in (None, "")
    }
    if owner is not None:
        filters["user_id"] = owner
    return filters or None


async def require_record(
    repository: Any,
    domain: str,
    record_id: str,
    operator: str,
    *,
    resource: str,
    code: str = "",
) -> dict[str, Any]:
    """读取平台资源行并校验访问权；不存在按 404 语义拒绝。"""
    record = await repository.get(domain, record_id)
    return await require_record_access(
        record,
        operator,
        resource=resource,
        code=code or str(record_id or ""),
    )


async def require_record_access(
    record: dict[str, Any] | None,
    operator: str,
    *,
    resource: str,
    code: str = "",
    allow_reviewer: bool = True,
) -> dict[str, Any]:
    """校验平台资源行的 owner；不存在返回 404 语义的 OwnershipError。"""
    if record is None:
        raise OwnershipError(resource, code or "", status_code=404)
    owner = record_owner(record)
    if owner and owner == operator:
        return record
    if allow_reviewer and await has_full_access(operator):
        return record
    raise OwnershipError(resource, code or str(record.get("id") or ""))


async def require_agent_owner(
    service: Any,
    agent_code: str,
    operator: str,
    *,
    allow_reviewer: bool = True,
) -> dict[str, Any]:
    """读取智能体并校验 owner；返回已读取的智能体视图。"""
    agent = await service.get_agent(agent_code)
    owner = agent_owner(agent)
    if owner and owner == operator:
        return agent
    if allow_reviewer and await has_full_access(operator):
        return agent
    raise OwnershipError("智能体", agent_code)
