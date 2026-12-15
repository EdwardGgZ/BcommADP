"""自定义技能上传：平台解析，SDK skill_config 落库。"""

from __future__ import annotations

import asyncio
import io
import unittest
import zipfile
from typing import Any
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from bocomadp.products import skillhub
from bocomadp.sdk.manage_client import ManageClientError


class _FakeManageClient:
    def __init__(self) -> None:
        self.created: list[tuple[str, dict[str, Any], str | None]] = []

    async def create_resource(
        self,
        resource: str,
        payload: dict[str, Any],
        *,
        operator: str | None = None,
    ) -> dict[str, Any]:
        self.created.append((resource, payload, operator))
        return {"item": payload}


class TestSkillUpload(unittest.TestCase):
    def setUp(self) -> None:
        self.client = _FakeManageClient()
        app = FastAPI()
        app.include_router(skillhub.router)
        self._patches = [
            patch.object(skillhub, "ManageClient", return_value=self.client),
            patch.object(
                skillhub.SdkAdapterSettings,
                "from_env",
                return_value=object(),
            ),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in reversed(self._patches):
            item.stop()

    def _call(self, filename: str, content: bytes) -> httpx.Response:
        app = FastAPI()
        app.include_router(skillhub.router)

        async def run() -> httpx.Response:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client:
                return await client.post(
                    "/api/workspace/skill/upload",
                    files={"file": (filename, content, "application/octet-stream")},
                    data={"user_code": "alice"},
                )

        return asyncio.run(run())

    def test_zip_upload_writes_sdk_skill_config(self) -> None:
        markdown = (
            "---\nname: report-skill\ndescription: 研报技能\n---\n"
            "# 研报技能\n\n生成研报。"
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("report-skill/SKILL.md", markdown)
        response = self._call("report.zip", buffer.getvalue())

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.json(),
            {
                "skill_code": "report-skill",
                "skill_name": "report-skill",
                "description": "研报技能",
                "source": "manual",
            },
        )
        self.assertEqual(len(self.client.created), 1)
        resource, payload, operator = self.client.created[0]
        self.assertEqual(resource, "skills")
        self.assertEqual(operator, "alice")
        self.assertEqual(payload["source"], "manual")
        self.assertEqual(payload["content"], "# 研报技能\n\n生成研报。")

    def test_zip_without_skill_md_is_rejected(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("README.md", "no skill")
        response = self._call("broken.zip", buffer.getvalue())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.created, [])

    def test_sdk_conflict_maps_to_409(self) -> None:
        async def conflict(*args: Any, **kwargs: Any) -> None:
            raise ManageClientError(409, "duplicate_config_key")

        self.client.create_resource = conflict  # type: ignore[method-assign]
        response = self._call("report.md", b"# report\n")
        self.assertEqual(response.status_code, 409)


if __name__ == "__main__":
    unittest.main()
