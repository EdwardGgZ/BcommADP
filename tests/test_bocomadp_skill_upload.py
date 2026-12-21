"""自定义技能上传：保存到当前用户私有技能空间，不写公共技能库。"""

from __future__ import annotations

import asyncio
import io
import tempfile
import unittest
import zipfile
from typing import Any
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from identity_support import install_test_identity

from bocomadp.products import skillhub
from bocomadp.products.store import InMemoryProductRepository
from bocomadp.services.skill_service import SkillService


class _FakeManageClient:
    def __init__(self, public_items: list[dict[str, Any]] | None = None) -> None:
        self.created: list[tuple[str, dict[str, Any], str | None]] = []
        self.public_items = public_items or []

    async def create_resource(
        self,
        resource: str,
        payload: dict[str, Any],
        *,
        operator: str | None = None,
    ) -> dict[str, Any]:
        self.created.append((resource, payload, operator))
        return {"item": payload}

    async def list_resources(self, resource: str, **kwargs: Any) -> dict[str, Any]:
        return {"items": list(self.public_items), "total": len(self.public_items)}


class TestSkillUpload(unittest.TestCase):
    def setUp(self) -> None:
        self.client = _FakeManageClient()
        self.repo = InMemoryProductRepository()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.service = SkillService(self.client, repository=self.repo)
        self._patches = [
            patch.object(skillhub, "_skill_service", return_value=self.service),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in reversed(self._patches):
            item.stop()

    def _call(
        self, filename: str, content: bytes, *, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        app = FastAPI()
        install_test_identity(app)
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
                    headers={"X-User-ID": "alice", **(headers or {})},
                )

        return asyncio.run(run())

    def test_zip_upload_saves_private_skill_for_user(self) -> None:
        markdown = (
            "---\nname: report-skill\ndescription: 研报技能\n---\n"
            "# 研报技能\n\n生成研报。"
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("report-skill/SKILL.md", markdown)
            archive.writestr("report-skill/scripts/run.py", "print('ok')\n")
        response = self._call("report.zip", buffer.getvalue())

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.json(),
            {
                "skill_code": "report-skill",
                "skill_name": "report-skill",
                "description": "研报技能",
                "source": "upload",
            },
        )
        # 不写 SDK 公共技能库
        self.assertEqual(self.client.created, [])
        records = asyncio.run(
            self.repo.list("skills", filters={"user_id": "alice", "name": "report-skill"})
        )
        self.assertEqual(len(records), 1)
        payload = records[0]["payload"]
        self.assertEqual(payload["source"], "upload")
        self.assertIn("研报技能", payload["markdown"])
        self.assertIn("scripts/run.py", payload["files"])
        # 其他用户不可见
        bob = asyncio.run(self.service.list_my_skills("bob"))
        self.assertEqual(bob["items"], [])

    def test_header_user_overrides_form_user(self) -> None:
        response = self._call(
            "mine.md",
            b"# mine\n",
            headers={"X-User-ID": "bob"},
        )
        self.assertEqual(response.status_code, 201)
        records = asyncio.run(
            self.repo.list("skills", filters={"user_id": "bob"})
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(
            asyncio.run(self.repo.list("skills", filters={"user_id": "alice"})), []
        )

    def test_zip_without_skill_md_is_rejected(self) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("README.md", "no skill")
        response = self._call("broken.zip", buffer.getvalue())
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.created, [])

    def test_duplicate_private_skill_maps_to_409(self) -> None:
        first = self._call("report.md", b"# report\n")
        self.assertEqual(first.status_code, 201)
        second = self._call("report.md", b"# report\n")
        self.assertEqual(second.status_code, 409)

    def test_public_skill_code_conflict_maps_to_409(self) -> None:
        self.client.public_items = [{"skillCode": "report"}]
        response = self._call("report.md", b"# report\n")
        self.assertEqual(response.status_code, 409)


if __name__ == "__main__":
    unittest.main()
