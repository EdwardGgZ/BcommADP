"""原平台编排配置到 SDK PatternType 的映射。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class OrchestrationError(ValueError):
    """编排配置非法。"""


@dataclass(frozen=True)
class OrchestrationMapping:
    """映射后的 SDK 编排描述。"""

    pattern_type: str
    nodes: list[str] = field(default_factory=list)
    edges: list[tuple[str, str]] = field(default_factory=list)
    sequence: list[str] | None = None
    adapter: str = "sdk"


def validate_handoffs(
    handoff_relations: list[dict[str, Any]],
    members: list[str],
) -> list[tuple[str, str]]:
    """校验交接关系，返回规范化后的边集。"""
    member_set = set(members)
    if len(member_set) != len(members):
        raise OrchestrationError("duplicate members are not allowed")

    edges: list[tuple[str, str]] = []
    for relation in handoff_relations:
        source = relation.get("from")
        targets = relation.get("to") or []
        if isinstance(targets, str):
            targets = [targets]
        if source not in member_set:
            raise OrchestrationError(f"unknown handoff source: {source!r}")
        for target in targets:
            if target not in member_set:
                raise OrchestrationError(
                    f"unknown handoff target: {target!r}"
                )
            if target == source:
                raise OrchestrationError("self handoff is not allowed")
            edges.append((source, target))
    return edges


def _linear_order(
    edges: list[tuple[str, str]], members: list[str]
) -> list[str] | None:
    next_map: dict[str, str] = {}
    indegree = {member: 0 for member in members}

    for source, target in edges:
        if source in next_map:
            return None
        next_map[source] = target
        indegree[target] += 1

    starts = [member for member in members if indegree[member] == 0]
    if len(starts) != 1:
        return None

    order: list[str] = []
    current: str | None = starts[0]
    seen: set[str] = set()
    while current and current not in seen:
        order.append(current)
        seen.add(current)
        current = next_map.get(current)

    if len(order) != len(members):
        return None
    return order


def map_orchestration(config: dict[str, Any]) -> OrchestrationMapping:
    """把原平台团队/工作流配置映射为 SDK 编排描述。"""
    members = [str(item) for item in (config.get("members") or [])]
    relations = config.get("handoff_relations") or []
    mode = config.get("collaboration_mode") or "workflow"

    if mode == "free_handoff":
        leader = config.get("leader")
        pattern = "SUPERVISOR" if leader in members else "MSGHUB"
        return OrchestrationMapping(
            pattern_type=pattern,
            nodes=members,
            adapter="business_tool_layer",
        )

    edges = validate_handoffs(relations, members)
    sequence = _linear_order(edges, members)
    if sequence is not None:
        return OrchestrationMapping(
            pattern_type="PIPELINE_SEQUENTIAL",
            nodes=members,
            edges=edges,
            sequence=sequence,
        )

    return OrchestrationMapping(
        pattern_type="GRAPH",
        nodes=members,
        edges=edges,
        adapter="graph_preassembled",
    )
