"""框架适配器 SPI 与自定义知识库端口回归测试。"""

from __future__ import annotations

import asyncio
import ast
import os
import unittest
from typing import Any
from unittest.mock import patch

from bocomadp import adapters
from bocomadp.adapters.knowledge import PlatformKnowledgePort
from bocomadp.adapters.spi import (
    DEFAULT_FRAMEWORK,
    FRAMEWORK_ENV,
    REQUIRED_PORTS,
    FrameworkAdapter,
    available_adapters,
    configured_framework,
    get_adapter,
    register_adapter,
    reset_adapters,
)
from bocomadp.sdk.ports import KnowledgePort


def _make_fake_port_class() -> type:
    """按 REQUIRED_PORTS 的方法集合生成满足各协议的桩类型。"""
    attrs: dict[str, Any] = {}
    for port in REQUIRED_PORTS:
        for name, member in vars(port).items():
            if name.startswith("_") or not callable(member):
                continue
            attrs[name] = lambda self, *args, **kwargs: None
    return type("FakePort", (), attrs)


_FakePort = _make_fake_port_class()


class _FakeAdapter:
    name = "fake"

    def __init__(self) -> None:
        self.ports = {port: _FakePort() for port in REQUIRED_PORTS}
        self.auth_calls = 0

    def resolve(self, port_type: type) -> Any:
        return self.ports[port_type]

    def register_session_auth_provider(self) -> None:
        self.auth_calls += 1


class _BrokenAdapter:
    name = "broken"

    def resolve(self, port_type: type) -> Any:
        raise KeyError(port_type.__name__)

    def register_session_auth_provider(self) -> None:
        return None


class _FakeSearchService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    async def search_knowledge(
        self, query: str, *, user_code: str = ""
    ) -> dict[str, Any]:
        self.calls.append(("knowledge", query, user_code))
        return {
            "available": True,
            "message": "",
            "query": query,
            "results": [{"content": "hit", "title": "doc"}],
            "total": 1,
        }

    async def search_faq(
        self, query: str, *, user_code: str = ""
    ) -> dict[str, Any]:
        self.calls.append(("faq", query, user_code))
        return {
            "available": True,
            "message": "",
            "query": query,
            "results": [{"content": "faq", "qa_type": "FAQ"}],
            "total": 1,
        }


class AdapterSpiTest(unittest.TestCase):
    def setUp(self) -> None:
        reset_adapters()

    def tearDown(self) -> None:
        reset_adapters()

    def test_builtin_adapter_registered_and_satisfies_contract(self) -> None:
        self.assertIn(DEFAULT_FRAMEWORK, available_adapters())
        adapter = get_adapter()
        self.assertIsInstance(adapter, FrameworkAdapter)
        self.assertEqual(adapter.name, DEFAULT_FRAMEWORK)
        for port in REQUIRED_PORTS:
            self.assertIsInstance(adapter.resolve(port), port)

    def test_default_framework_when_env_absent(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(FRAMEWORK_ENV, None)
            self.assertEqual(configured_framework(), DEFAULT_FRAMEWORK)
            self.assertEqual(get_adapter().name, DEFAULT_FRAMEWORK)

    def test_reject_incomplete_adapter(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            register_adapter("broken", _BrokenAdapter())
        self.assertIn("无法解析端口", str(ctx.exception))
        self.assertNotIn("broken", available_adapters())

    def test_unknown_framework_fails_fast_with_available_list(self) -> None:
        with self.assertRaises(LookupError) as ctx:
            get_adapter("missing")
        self.assertIn(DEFAULT_FRAMEWORK, str(ctx.exception))

    def test_register_and_select_second_framework(self) -> None:
        fake = _FakeAdapter()
        register_adapter("fake", fake)
        with patch.dict(os.environ, {FRAMEWORK_ENV: "fake"}):
            self.assertEqual(configured_framework(), "fake")
            self.assertIs(get_adapter(), fake)
            # 门面随选中框架分发，业务代码无需改动。
            from bocomadp.sdk.ports import AgentConfigPort, SessionContextPort

            self.assertIs(adapters.get_agent_config_policy(), fake.ports[AgentConfigPort])
            self.assertIs(adapters.get_session_context(), fake.ports[SessionContextPort])
            adapters.register_session_auth_provider()
            self.assertEqual(fake.auth_calls, 1)

    def test_facade_exports_all_required_ports(self) -> None:
        for port in REQUIRED_PORTS:
            self.assertIsInstance(get_adapter().resolve(port), port)


class KnowledgePortTest(unittest.TestCase):
    def test_platform_knowledge_port_delegates_to_service(self) -> None:
        service = _FakeSearchService()
        port = PlatformKnowledgePort(service)
        self.assertIsInstance(port, KnowledgePort)
        result = asyncio.run(port.search_knowledge("报销", user_code="u1"))
        self.assertTrue(result["available"])
        self.assertEqual(result["total"], 1)
        self.assertEqual(service.calls, [("knowledge", "报销", "u1")])
        faq = asyncio.run(port.search_faq("年假", user_code="u2"))
        self.assertEqual(faq["results"][0]["qa_type"], "FAQ")
        self.assertEqual(service.calls[-1], ("faq", "年假", "u2"))

    def test_get_knowledge_port_resolves_platform_backend(self) -> None:
        port = adapters.get_knowledge_port()
        self.assertIsInstance(port, KnowledgePort)
        self.assertIsInstance(port, PlatformKnowledgePort)

    def test_unknown_knowledge_backend_fails_fast(self) -> None:
        with patch("bocomadp.capabilities.get_backend", return_value="unknown"):
            with self.assertRaises(LookupError):
                adapters.get_knowledge_port()


class BoundaryCheckerTest(unittest.TestCase):
    def test_detects_direct_framework_factory_import(self) -> None:
        import tests.test_sdk_boundary as boundary

        source = (
            "from ..adapters.bocomagent import get_runtime_config\n"
            "from bocomadp.adapters.bocomagent import get_session_context\n"
            "from ..adapters.bocomagent.concurrency import concurrency_config\n"
        )
        tree = ast.parse(source)
        probe = boundary.PACKAGE_ROOT / "products" / "x.py"
        found: list[str] = []
        for node in tree.body:
            assert isinstance(node, ast.ImportFrom)
            found.extend(
                alias.name
                for alias in node.names
                if boundary._absolute_module(probe, node)
                == "bocomadp.adapters.bocomagent"
                and alias.name in boundary.FACADE_FACTORIES
            )
        self.assertEqual(
            found, ["get_runtime_config", "get_session_context"]
        )


if __name__ == "__main__":
    unittest.main()
