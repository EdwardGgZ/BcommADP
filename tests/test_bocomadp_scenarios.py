"""场景框架契约与注册测试（不依赖真实 SDK）。"""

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


class SceneEventMapTests(TestCase):
    def test_different_mappings_produce_different_events(self):
        from bocomadp.scenarios.event_map import SceneEventMapper

        payload = {"delta": "hi", "ignored": "x"}
        first = SceneEventMapper(EventMapping(mapping={"A": "first"})).map(
            "A", payload, event_id="1"
        )
        second = SceneEventMapper(EventMapping(mapping={"A": "second"})).map(
            "A", payload, event_id="1"
        )
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual(first.event, "first")
        self.assertEqual(second.event, "second")
        self.assertEqual(first.data, {"delta": "hi"})
        self.assertEqual(first.id, "1")

    def test_unmapped_event_is_dropped(self):
        from bocomadp.scenarios.event_map import SceneEventMapper

        mapper = SceneEventMapper(EventMapping(mapping={"A": "a"}))
        self.assertIsNone(mapper.map("OTHER", {}, event_id="1"))

    def test_stream_replays_after_last_event_id(self):
        from bocomadp.scenarios.event_map import SceneEventStream, encode_sse

        stream = SceneEventStream(
            EventMapping(mapping={"A": "alpha", "B": "beta"})
        )
        stream.publish("s1", "A", {"delta": "1"}, event_id="e1")
        stream.publish("s1", "UNMAPPED", {}, event_id="e2")
        stream.publish("s1", "B", {"delta": "2"}, event_id="e3")
        stream.publish("s2", "A", {"delta": "x"}, event_id="e9")

        self.assertEqual([e.id for e in stream.replay("s1")], ["e1", "e3"])
        self.assertEqual([e.id for e in stream.replay("s1", "e1")], ["e3"])
        self.assertEqual([e.id for e in stream.replay("s1", "e3")], [])
        self.assertEqual([e.id for e in stream.replay("s1", "evicted")], ["e1", "e3"])
        sse = stream.replay_sse("s1", "e1")
        self.assertIn("id: e3\n", sse)
        self.assertIn("event: beta\n", sse)
        self.assertTrue(sse.endswith("\n\n"))
        self.assertEqual(
            encode_sse(stream.replay("s1")[0]),
            'id: e1\nevent: alpha\ndata: {"delta":"1"}\n\n',
        )

    def test_replay_buffer_is_bounded(self):
        from bocomadp.scenarios.event_map import EventReplayBuffer, SceneEvent

        buffer = EventReplayBuffer(max_events=2)
        buffer.append("s1", SceneEvent(id="1", event="a", data={}))
        buffer.append("s1", SceneEvent(id="2", event="a", data={}))
        buffer.append("s1", SceneEvent(id="3", event="a", data={}))
        self.assertEqual([e.id for e in buffer.replay("s1")], ["2", "3"])


class _MemoryTaskStore:
    def __init__(self):
        self.records = {}

    async def load(self, scene_code, task_id):
        record = self.records.get((scene_code, task_id))
        return dict(record) if record is not None else None

    async def save(self, scene_code, task_id, record):
        self.records[(scene_code, task_id)] = dict(record)


class TaskStateMachineTests(TestCase):
    def test_two_scenes_reuse_abstract_with_their_own_fields(self):
        import asyncio

        from bocomadp.scenarios.task_state import TaskStateError, TaskStateMachine

        spec_a = TaskStateSpec(
            states=("draft", "confirmed", "running", "cancelled", "done"),
            initial="draft",
            terminal=("done", "cancelled"),
            transitions={
                "confirm": {"draft": "confirmed"},
                "execute": {"confirmed": "running"},
                "follow_up": {"running": "running"},
                "cancel": {
                    "draft": "cancelled",
                    "confirmed": "cancelled",
                    "running": "cancelled",
                },
            },
            state_field="status",
        )
        spec_b = TaskStateSpec(
            states=("planning", "in_progress", "finished"),
            initial="planning",
            terminal=("finished",),
            transitions={
                "confirm": {"planning": "in_progress"},
                "finish": {"in_progress": "finished"},
                "retry": {"finished": "in_progress"},
            },
            state_field="phase",
        )
        store = _MemoryTaskStore()
        machine_a = TaskStateMachine(scene_code="scene_a", spec=spec_a, store=store)
        machine_b = TaskStateMachine(scene_code="scene_b", spec=spec_b, store=store)

        async def scenario():
            created_a = await machine_a.create("t1", {"title": "A"})
            self.assertEqual(created_a["status"], "draft")
            await machine_a.confirm("t1")
            await machine_a.execute("t1")
            self.assertEqual((await machine_a.follow_up("t1"))["status"], "running")
            await machine_a.cancel("t1")
            self.assertEqual((await machine_a.get("t1"))["status"], "cancelled")

            created_b = await machine_b.create("t2", {"title": "B"})
            self.assertEqual(created_b["phase"], "planning")
            await machine_b.confirm("t2")
            self.assertEqual((await machine_b.get("t2"))["phase"], "in_progress")
            await machine_b.apply("t2", "finish")
            self.assertEqual((await machine_b.get("t2"))["phase"], "finished")
            self.assertEqual((await machine_b.retry("t2"))["phase"], "in_progress")

            with self.assertRaises(TaskStateError):
                await machine_a.create("t1")
            with self.assertRaises(TaskStateError):
                await machine_a.apply("missing", "confirm")
            with self.assertRaises(TaskStateError):
                await machine_a.execute("t1")

        asyncio.run(scenario())

    def test_unknown_target_state_is_rejected(self):
        import asyncio

        from bocomadp.scenarios.task_state import TaskStateError, TaskStateMachine

        spec = TaskStateSpec(
            states=("a",),
            initial="a",
            terminal=(),
            transitions={"go": {"a": "missing"}},
        )
        machine = TaskStateMachine(
            scene_code="s", spec=spec, store=_MemoryTaskStore()
        )

        async def scenario():
            await machine.create("t")
            with self.assertRaises(TaskStateError):
                await machine.apply("t", "go")

        asyncio.run(scenario())
