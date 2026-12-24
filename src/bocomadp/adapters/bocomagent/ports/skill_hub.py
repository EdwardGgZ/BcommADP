"""``SkillHubPort`` 的 bocomagent 实现。

复用 SDK 的交心技能市场客户端与令牌通道，把技能归档取回内存，交给平台
技能服务落入用户私有空间；**不调用** SDK 的全局安装/落库接口，避免用户
下载直接污染公共技能库。
"""

from __future__ import annotations


class BocomAgentSkillHub:
    """基于 SDK ``JiaoXinSkillHub`` 的技能归档下载。"""

    async def download_archive(
        self,
        name: str,
        *,
        namespace_slug: str = "Global",
        channel: str = "",
        version: str | None = None,
        login_name: str = "",
    ) -> tuple[str, bytes]:
        from bocomagent.skill.hub_auth import (
            get_skill_token_provider,
            resolve_skillhub_base_url,
            resolve_skillhub_channel,
        )
        from bocomagent.skill.jiaoxin_hub import (
            HubError,
            JiaoXinSkillHub,
            SKILL_TOKEN_HEADER,
        )

        resolved_channel = channel or resolve_skillhub_channel()
        base_url = resolve_skillhub_base_url()
        token = await get_skill_token_provider(
            login_name, resolved_channel
        ).get(resolved_channel)
        try:
            async with JiaoXinSkillHub(
                token=token,
                token_header=SKILL_TOKEN_HEADER,
                base_url=base_url,
            ) as hub:
                archive = await hub.download(
                    name,
                    namespace_slug=namespace_slug or "Global",
                    channel=resolved_channel,
                    version=version,
                )
                chunks: list[bytes] = []
                async for chunk in archive.stream:
                    chunks.append(chunk)
                return archive.format, b"".join(chunks)
        except HubError as exc:
            raise RuntimeError(exc.message) from exc
