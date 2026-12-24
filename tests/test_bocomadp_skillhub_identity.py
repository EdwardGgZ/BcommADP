"""SkillHub 按当前用户 OA 鉴权与运行期会话登录名透传测试。"""

from __future__ import annotations

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


class _FakeHub:
    instances: list["_FakeHub"] = []

    def __init__(self, *, token, token_header, base_url) -> None:
        self.token = token
        self.token_header = token_header
        self.base_url = base_url
        self.download_kwargs: dict = {}
        type(self).instances.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def _stream(self):
        yield b"zip-bytes"

    async def download(self, name: str, **kwargs):
        self.download_kwargs = {"name": name, **kwargs}
        return SimpleNamespace(format="zip", stream=self._stream())


class SkillHubIdentityTests(unittest.TestCase):
    def test_download_archive_uses_current_user_login_name(self) -> None:
        _FakeHub.instances = []
        provider = MagicMock()
        provider.get = AsyncMock(return_value="user-token")

        with patch(
            "bocomagent.skill.hub_auth.get_skill_token_provider",
            return_value=provider,
        ) as get_provider, patch(
            "bocomagent.skill.hub_auth.resolve_skillhub_channel",
            return_value="aioffice",
        ), patch(
            "bocomagent.skill.hub_auth.resolve_skillhub_base_url",
            return_value="http://hub.test",
        ), patch(
            "bocomagent.skill.jiaoxin_hub.JiaoXinSkillHub",
            _FakeHub,
        ):
            from bocomadp.adapters.bocomagent.ports.skill_hub import (
                BocomAgentSkillHub,
            )

            fmt, raw = asyncio.run(
                BocomAgentSkillHub().download_archive(
                    "mail-skill", login_name="oa_alice"
                )
            )

        self.assertEqual((fmt, raw), ("zip", b"zip-bytes"))
        get_provider.assert_called_once_with("oa_alice", "aioffice")
        provider.get.assert_awaited_once_with("aioffice")
        self.assertEqual(_FakeHub.instances[0].token, "user-token")

    def test_session_params_carry_trusted_login_name_and_user_code(self) -> None:
        try:
            from bocomagent.common.core.session_context import (
                clear_session_params,
                resolve_and_set_session_params,
            )
        except ImportError:
            self.skipTest("bocomagent SDK 不可用")
        from bocomadp.adapters.bocomagent.ports.session_context import (
            register_session_auth_provider,
        )

        register_session_auth_provider()
        clear_session_params()
        request = SimpleNamespace(
            state=SimpleNamespace(guwp_token="token-xyz")
        )
        current_user = SimpleNamespace(
            user_id="user-code-alice", login_name="oa_alice"
        )
        try:
            params = resolve_and_set_session_params(
                request=request,
                current_user=current_user,
                session_id="session-1",
                user_context={
                    "login_name": "spoofed-login",
                    "custom_params": json.dumps({"userCode": "spoofed-user"}),
                },
            )
        finally:
            clear_session_params()

        self.assertEqual(params.get("login_name"), "oa_alice")
        self.assertEqual(params.get("guwp_token"), "token-xyz")
        custom = json.loads(params["custom_params"])
        self.assertEqual(custom["userCode"], "user-code-alice")


if __name__ == "__main__":
    unittest.main()
