"""Workspace 上传与产物门面单元测试（不依赖真实 SDK）。"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bocomadp.products import operations
from bocomadp.products.store import InMemoryProductRepository
from bocomadp.sdk.manage_client import ManageClientError, ManageFileResponse
from bocomadp.services import upload_service
from bocomadp.services.upload_service import UploadService, build_message_content


class _FakeWorkspace:
    def __init__(self, basedir: Path) -> None:
        self.basedir = basedir

    def enabled(self) -> bool:
        return True

    async def write_input(
        self, *, user_id, agent_code, session_id, isolation, filename, content
    ) -> str | None:
        target = self.basedir / session_id / "inputs"
        target.mkdir(parents=True, exist_ok=True)
        (target / filename).write_bytes(content)
        return f"inputs/{filename}"

    async def list_outputs(
        self, *, user_id, agent_code, session_id, isolation
    ) -> list[dict]:
        target = self.basedir / session_id / "outputs"
        if not target.exists():
            return []
        return [
            {"name": path.name, "size": path.stat().st_size}
            for path in sorted(target.iterdir())
            if path.is_file()
        ]

    async def read_output(
        self, *, user_id, agent_code, session_id, isolation, filename
    ) -> bytes | None:
        target = self.basedir / session_id / "outputs" / filename
        return target.read_bytes() if target.is_file() else None


class _FakeRuntimeConfig:
    def __init__(self, oss: bool = False) -> None:
        self.oss = oss

    def oss_configured(self) -> bool:
        return self.oss


class _FakeClient:
    async def upload_multimodal(self, **kwargs):
        return {
            "success": True,
            "kind": "document",
            "fileId": "abc123",
            "filename": "季度报告.pdf",
            "size": 12,
            "url": "https://oss.example/obj",
            "viewPath": "u1/s1/abc123.pdf",
        }


class UploadServiceTests(unittest.TestCase):
    def _run_local(self, repo: InMemoryProductRepository):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        workspace = _FakeWorkspace(Path(tmp.name))
        service = UploadService(
            client=_FakeClient(),
            workspace=workspace,
            repository=repo,
        )
        with patch.object(
            upload_service, "BLOB_ROOT", Path(tmp.name) / "blobs"
        ), patch.object(
            upload_service, "get_runtime_config",
            return_value=_FakeRuntimeConfig(oss=False),
        ), patch.object(
            upload_service.PlatformSettings,
            "from_env",
            return_value=type("S", (), {"workspace_isolation": "session"})(),
        ):
            result = asyncio.run(
                service.upload(
                    filename="季度报告.pdf",
                    content=b"hello report",
                    content_type="application/pdf",
                    session_id="s1",
                    agent_code="_agent-creator",
                    user_id="alice",
                )
            )
        self.assertEqual(result["filename"], "季度报告.pdf")
        self.assertEqual(result["size"], len(b"hello report"))
        self.assertIn("/api/files/upload/download", result["url"])
        self.assertTrue(
            (Path(tmp.name) / "s1" / "inputs" / "季度报告.pdf").is_file()
        )
        self.assertTrue(
            (Path(tmp.name) / "blobs" / "s1" / "季度报告.pdf").is_file()
        )
        return result

    def test_local_upload_writes_workspace_inputs_and_record(self) -> None:
        repo = InMemoryProductRepository()
        result = self._run_local(repo)
        records = asyncio.run(repo.list("uploads", filters={"user_id": "alice"}))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["id"], result["upload_id"])
        self.assertEqual(
            records[0]["payload"]["workspace_input"], "inputs/季度报告.pdf"
        )

    def test_oss_upload_uses_sdk_multimodal_and_view_url(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        workspace = _FakeWorkspace(Path(tmp.name))
        repo = InMemoryProductRepository()
        service = UploadService(
            client=_FakeClient(),
            workspace=workspace,
            repository=repo,
        )
        with patch.object(
            upload_service, "get_runtime_config",
            return_value=_FakeRuntimeConfig(oss=True),
        ):
            result = asyncio.run(
                service.upload(
                    filename="季度报告.pdf",
                    content=b"hello report",
                    content_type="application/pdf",
                    session_id="s1",
                    agent_code="_agent-creator",
                    user_id="alice",
                    headers={"guwp-token": "t"},
                )
            )
        self.assertIn("/api/files/upload/download", result["url"])
        self.assertIn("session_id=s1", result["url"])
        self.assertEqual(result["view_path"], "u1/s1/abc123.pdf")
        self.assertEqual(result["file_id"], "abc123")
        self.assertEqual(result["filename"], "季度报告.pdf")
        records = asyncio.run(repo.list("uploads", filters={"user_id": "alice"}))
        self.assertEqual(records[0]["payload"]["storage"], "oss")
        self.assertEqual(records[0]["payload"]["view_path"], "u1/s1/abc123.pdf")

    def test_build_message_content_keeps_plain_text_without_uploads(self) -> None:
        self.assertEqual(build_message_content("你好", []), "你好")
        blocks = build_message_content(
            "请看附件",
            [{"filename": "a.pdf", "url": "/api/files/upload/download?x=1"}],
        )
        self.assertEqual(blocks[0], {"type": "text", "text": "请看附件"})
        self.assertEqual(blocks[1]["type"], "file_url")
        self.assertEqual(blocks[1]["file_url"]["name"], "a.pdf")
        oss_blocks = build_message_content(
            "",
            [
                {
                    "filename": "abc123.pdf",
                    "url": "/api/files/upload/download?x=1",
                    "view_path": "u1/s1/abc123.pdf",
                }
            ],
        )
        self.assertEqual(
            oss_blocks[0]["file_url"]["url"],
            "/api/multimodal/view/u1/s1/abc123.pdf",
        )


class WorkspaceOutputFacadeTests(unittest.TestCase):
    def test_output_items_include_download_url(self) -> None:
        items = operations._output_items(
            [{"name": "report.md", "size": 2}],
            session_id="s1",
            agent_code="_agent-creator",
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["name"], "report.md")
        self.assertIn("/api/workspace/files/download", items[0]["downloadUrl"])
        self.assertIn("path=report.md", items[0]["downloadUrl"])

    def test_sdk_outputs_400_falls_back_to_workspace_port(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        workspace = _FakeWorkspace(Path(tmp.name))

        class _Client:
            async def list_session_outputs(self, session_id, **kwargs):
                raise ManageClientError(400, "workspace_backend_unsupported")

        class _Request:
            headers = {}
            state = SimpleNamespace(user=SimpleNamespace(user_id="alice"))

        with patch.object(
            operations, "get_backend", return_value="sdk"
        ), patch.object(
            operations, "_client", return_value=_Client()
        ), patch.object(
            operations,
            "get_workspace_files",
            return_value=workspace,
        ):
            result = asyncio.run(
                operations.list_workspace_files(
                    _Request(), agent_code="_agent-creator", session_id="s1"
                )
            )
        self.assertEqual(result, {"items": [], "total": 0})
        out_dir = Path(tmp.name) / "s1" / "outputs"
        out_dir.mkdir(parents=True)
        (out_dir / "report.md").write_text("ok", encoding="utf-8")
        with patch.object(
            operations, "get_backend", return_value="sdk"
        ), patch.object(
            operations, "_client", return_value=_Client()
        ), patch.object(
            operations,
            "get_workspace_files",
            return_value=workspace,
        ):
            listed = asyncio.run(
                operations.list_workspace_files(
                    _Request(), agent_code="_agent-creator", session_id="s1"
                )
            )
        self.assertEqual(listed["total"], 1)
        self.assertEqual(listed["items"][0]["name"], "report.md")

    def test_sdk_outputs_rewrite_download_url_to_platform_facade(self) -> None:
        class _Client:
            async def list_session_outputs(self, session_id, **kwargs):
                return {
                    "sessionId": session_id,
                    "agentCode": "agent-1",
                    "items": [
                        {
                            "name": "report.md",
                            "size": 2,
                            "downloadUrl": (
                                "/api/sessions/s1/outputs/report.md/download"
                            ),
                        }
                    ],
                }

        class _Request:
            headers = {}
            state = SimpleNamespace(user=SimpleNamespace(user_id="alice"))

        with patch.object(
            operations, "_sdk_outputs_supported", return_value=True
        ), patch.object(
            operations, "_client", return_value=_Client()
        ):
            result = asyncio.run(
                operations.list_workspace_files(
                    _Request(), agent_code="agent-1", session_id="s1"
                )
            )
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["name"], "report.md")
        self.assertIn(
            "/api/workspace/files/download", result["items"][0]["downloadUrl"]
        )
        self.assertNotIn(
            "/api/sessions/s1/outputs", result["items"][0]["downloadUrl"]
        )

    def test_sdk_output_json_view_path_resolves_to_binary(self) -> None:
        class _Client:
            async def view_multimodal_scoped(
                self, user_id, session_id, object_name, *, download=False,
                identity_headers=None,
            ):
                self.call = (user_id, session_id, object_name, download)
                return ManageFileResponse(
                    content=b"report", media_type="application/octet-stream"
                )

        client = _Client()
        with patch.object(operations, "_client", return_value=client):
            result = asyncio.run(
                operations._resolve_sdk_file_result(
                    {
                        "sessionId": "s1",
                        "viewPath": "alice/s1/report.md",
                    },
                    identity_headers={"guwp-token": "t"},
                )
            )
        self.assertIsInstance(result, ManageFileResponse)
        self.assertEqual(result.content, b"report")
        self.assertEqual(client.call, ("alice", "s1", "report.md", True))


if __name__ == "__main__":
    unittest.main()
