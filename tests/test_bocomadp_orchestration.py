"""编排映射服务单元测试。"""

from __future__ import annotations

import unittest

from bocomadp import (
    OrchestrationError,
    map_orchestration,
    validate_handoffs,
)


class TestOrchestration(unittest.TestCase):
    def test_linear_workflow_maps_to_pipeline(self) -> None:
        mapping = map_orchestration(
            {
                "collaboration_mode": "workflow",
                "members": ["a", "b", "c"],
                "handoff_relations": [
                    {"from": "a", "to": ["b"]},
                    {"from": "b", "to": ["c"]},
                ],
            }
        )
        self.assertEqual(mapping.pattern_type, "PIPELINE_SEQUENTIAL")
        self.assertEqual(mapping.sequence, ["a", "b", "c"])

    def test_branching_workflow_maps_to_graph(self) -> None:
        mapping = map_orchestration(
            {
                "collaboration_mode": "workflow",
                "members": ["a", "b", "c"],
                "handoff_relations": [
                    {"from": "a", "to": ["b", "c"]},
                ],
            }
        )
        self.assertEqual(mapping.pattern_type, "GRAPH")
        self.assertEqual(mapping.edges, [("a", "b"), ("a", "c")])

    def test_free_handoff_maps_to_supervisor_when_leader_exists(self) -> None:
        mapping = map_orchestration(
            {
                "collaboration_mode": "free_handoff",
                "members": ["leader", "worker"],
                "leader": "leader",
            }
        )
        self.assertEqual(mapping.pattern_type, "SUPERVISOR")
        self.assertEqual(mapping.adapter, "business_tool_layer")

    def test_validate_handoffs_rejects_unknown_target(self) -> None:
        with self.assertRaises(OrchestrationError):
            validate_handoffs(
                [{"from": "a", "to": ["missing"]}], ["a", "b"]
            )

    def test_validate_handoffs_rejects_self_loop(self) -> None:
        with self.assertRaises(OrchestrationError):
            validate_handoffs([{"from": "a", "to": ["a"]}], ["a"])


if __name__ == "__main__":
    unittest.main()
