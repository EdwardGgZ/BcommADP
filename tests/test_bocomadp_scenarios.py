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
    NamingError,
    assert_no_version_suffix,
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
        with self.assertRaises(NamingError):
            scene_agent_code("Deep-Research", "writer")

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
            first = registry.bind("s1", {"scene_code": "s1", "agent_id": "a1"})
            second = registry.bind("s1", {"scene_code": "s1", "agent_id": "a2"})
            self.assertEqual(first, second)
            self.assertEqual(registry.get("s1")["agent_id"], "a1")

    def test_multiple_scenes(self):
        with TemporaryDirectory() as tmp:
            registry = SceneRegistry(Path(tmp) / "registry.json")
            registry.bind("s1", {"agent_id": "a1"})
            registry.bind("s2", {"agent_id": "a2"})
            self.assertEqual(len(registry.list()), 2)
