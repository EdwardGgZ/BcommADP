"""OpenAPI / Swagger 文档端点关闭测试（安全回归）。"""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from unittest import TestCase

from bocomadp.bootstrap import disable_openapi_docs


class DisableOpenApiDocsTests(TestCase):
    def test_doc_endpoints_return_404(self):
        app = FastAPI()

        @app.get("/api/health")
        def health():
            return {"ok": True}

        disable_openapi_docs(app)
        client = TestClient(app)

        for path in (
            "/openapi.json",
            "/api/openapi.json",
            "/docs",
            "/docs/oauth2-redirect",
            "/redoc",
            "/api/docs",
            "/api/redoc",
        ):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 404)

        self.assertEqual(client.get("/api/health").status_code, 200)
        self.assertIsNone(app.openapi_url)
        self.assertIsNone(app.docs_url)
        self.assertIsNone(app.redoc_url)
