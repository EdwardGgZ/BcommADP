"""场景框架契约与注册测试（不依赖真实 SDK）。"""

from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase

from bocomadp.scenarios.contracts import (
    EventMapping,
    IdentityMapping,
    TaskStateSpec,
)
from bocomadp.scenarios.locks import scene_lock
from bocomadp.scenarios.naming import (
    AGENT_CODE_PATTERN,
    NamingError,
    UNSCOPED_SCENE,
    assert_no_version_suffix,
    generated_agent_code,
    normalize_scene_code,
    scene_agent_code,
)
from bocomadp.scenarios.registry import SceneRegistry


class ScenarioContractsTests(TestCase):
    def test_event_mapping_is_data_driven(self):
        a = EventMapping(mapping={"RUN_STARTED": "a"})
        b = EventMapping(mapping={"RUN_STARTED": "b"})
        self.assertEqual(a.translate("RUN_STARTED", {}), "a")
        self.assertEqual(b.translate("RUN_STARTED", {}), "b")
        self.assertIsNone(a.translate("UNKNOWN", {}))

    def test_identity_mapping(self):
        mapping = IdentityMapping()
        result = mapping.map({"userId": "u1", "loginName": "alice"})
        self.assertEqual(result["id"], "u1")
        self.assertEqual(result["account"], "alice")
        self.assertEqual(result["permissions"], [])

    def test_task_state_spec(self):
        spec = TaskStateSpec(
            states=("draft", "done"), initial="draft", terminal=("done",)
        )
        self.assertTrue(spec.is_terminal("done"))
        self.assertFalse(spec.is_terminal("draft"))


class ScenarioNamingTests(TestCase):
    def test_scene_agent_code(self):
        self.assertEqual(scene_agent_code("deep_research", "writer"), "deep_research_writer")
        self.assertEqual(scene_agent_code("P2024146", "writer"), "P2024146_writer")
        with self.assertRaises(NamingError):
            scene_agent_code("Deep-Research", "writer")

    def test_generated_agent_code_uses_scene_and_ascii_slug(self):
        self.assertEqual(
            generated_agent_code("Writer Agent", "P2024146"),
            "P2024146_writer_agent",
        )
        self.assertEqual(generated_agent_code("helper", ""), "unscoped_helper")

    def test_generated_agent_code_falls_back_for_non_ascii_name(self):
        code = generated_agent_code("公开验证助手", "P2024146")
        self.assertTrue(code.startswith("P2024146_"))
        self.assertRegex(code, AGENT_CODE_PATTERN)
        self.assertGreater(len(code), len("P2024146_"))

    def test_normalize_scene_code(self):
        self.assertEqual(normalize_scene_code(None), UNSCOPED_SCENE)
        self.assertEqual(normalize_scene_code("  "), UNSCOPED_SCENE)
        self.assertEqual(normalize_scene_code(" P2024146 "), "P2024146")
        with self.assertRaises(NamingError):
            normalize_scene_code("P-2024")

    def test_version_suffix_forbidden(self):
        assert_no_version_suffix("deep_research_writer")
        with self.assertRaises(NamingError):
            assert_no_version_suffix("deep_research_writer__v1")


class SceneLockTests(TestCase):
    def test_same_scene_lock_is_reentrant_blocking(self):
        import threading

        entered = threading.Event()
        released = threading.Event()
        acquired = []

        def holder():
            with scene_lock("s1"):
                entered.set()
                released.wait(timeout=2)

        def contender():
            entered.wait(timeout=2)
            with scene_lock("s1"):
                acquired.append(True)

        t1 = threading.Thread(target=holder)
        t2 = threading.Thread(target=contender)
        t1.start()
        t2.start()
        entered.wait(timeout=2)
        self.assertEqual(acquired, [])
        released.set()
        t1.join(timeout=2)
        t2.join(timeout=2)
        self.assertEqual(acquired, [True])


class SceneRegistryTests(TestCase):
    def test_bind_is_idempotent(self):
        with TemporaryDirectory() as tmp:
            registry = SceneRegistry(Path(tmp) / "registry.json")
            first = registry.bind("s1", {"scene_code": "s1", "agent_code": "a1"})
            second = registry.bind("s1", {"scene_code": "s1", "agent_code": "a2"})
            self.assertEqual(first, second)
            self.assertEqual(registry.get("s1")["agent_code"], "a1")

    def test_multiple_scenes(self):
        with TemporaryDirectory() as tmp:
            registry = SceneRegistry(Path(tmp) / "registry.json")
            registry.bind("s1", {"agent_code": "a1"})
            registry.bind("s2", {"agent_code": "a2"})
            self.assertEqual(len(registry.list()), 2)
