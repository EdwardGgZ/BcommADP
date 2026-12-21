"""``UserOrgPort`` 的 bocomagent 实现。

取用户在 GUWP 的归属部门名称，供工具权限中间件按机构关键词判定。
"""

from __future__ import annotations


class BocomAgentUserOrg:
    """基于 SDK GUWP 客户端的机构查询。"""

    async def branch_names(self, user_code: str) -> tuple[str, ...]:
        from bocomagent.guwp import GuwpClient

        orgs = await GuwpClient().query_user_org_info_by_user_info(
            user_code=user_code
        )
        names = tuple(
            str(org.get("branchName") or "").strip()
            for org in (orgs or ())
            if isinstance(org, dict)
        )
        return tuple(name for name in names if name)
