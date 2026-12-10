"""Strict BPMN adapter for the explicitly structured ProcessGraph 1.1 subset."""

from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from app.schemas import ProcessGraph, ProcessGraphEdge, ProcessGraphNode
from app.services.bpmn_layout_text import activity_size, estimated_text_width
from app.services.process_graph_to_bpmn import (
    BPMN_NS,
    BPMNDI_NS,
    DC_NS,
    DI_NS,
    ProcessGraphToBpmnError,
)

_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
_KINDS = {
    "start_event": "startEvent",
    "end_event": "endEvent",
    "activity": "task",
    "sub_process": "subProcess",
    "xor_gateway": "exclusiveGateway",
    "and_gateway": "parallelGateway",
    "or_gateway": "inclusiveGateway",
}


@dataclass(frozen=True)
class Bounds:
    x: float
    y: float
    width: float
    height: float


def _tag(namespace: str, name: str) -> str:
    return f"{{{namespace}}}{name}"


def _error(code: str, detail: str, *, path: str | None = None) -> None:
    raise ProcessGraphToBpmnError(code, detail, path=path)


def _unique(values: list[str]) -> bool:
    return len(values) == len(set(values))


def _loop_error(index: int, field: str, detail: str, **counts: int) -> None:
    error = ProcessGraphToBpmnError("invalid_loop", detail, path=f"blocks.{index}.{field}")
    error.diagnostics = {"block_indices": [index], **{key: [value] for key, value in counts.items()}}
    raise error


def _reachable(start: str, adjacency: dict[str, list[str]]) -> set[str]:
    seen: set[str] = set()
    pending = [start]
    while pending:
        node = pending.pop()
        if node not in seen:
            seen.add(node)
            pending.extend(adjacency[node])
    return seen


def _order(scope_nodes: set[str], edges: list[ProcessGraphEdge]) -> list[str]:
    indegree = {node_id: 0 for node_id in scope_nodes}
    outgoing: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        indegree[edge.target] += 1
        outgoing[edge.source].append(edge.target)
    ready = deque(sorted(node_id for node_id, count in indegree.items() if count == 0))
    order: list[str] = []
    while ready:
        node_id = ready.popleft()
        order.append(node_id)
        for target in sorted(outgoing[node_id]):
            indegree[target] -= 1
            if indegree[target] == 0:
                ready.append(target)
        ready = deque(sorted(ready))
    if len(order) != len(scope_nodes):
        _error("undeclared_cycle", "Only a declared loop return edge may create a cycle.")
    return order


def _scope_id(node: ProcessGraphNode) -> str | None:
    return node.scope_id


def _validate(graph: ProcessGraph) -> dict[str | None, list[str]]:
    if graph.notation != "bpmn":
        _error("unsupported_notation", "ProcessGraph 1.1 generation requires notation=bpmn.")
    if graph.groups:
        _error("unsupported_groups", "ProcessGraph 1.1 groups must be empty.")
    nodes = {node.id: node for node in graph.nodes}
    edges = {edge.id: edge for edge in graph.edges}
    lanes = {lane.id: lane for lane in graph.lanes}
    all_ids = [*nodes, *edges, *(block.id for block in graph.blocks), *lanes]
    if not all(
        _unique([item.id for item in collection])
        for collection in (graph.nodes, graph.edges, graph.blocks, graph.lanes)
    ):
        _error("duplicate_id", "Node, edge, block, or lane identifiers are duplicated.")
    reserved = {
        "Definitions_ProcessGraph",
        "Process_ProcessGraph",
        "BPMNDiagram_ProcessGraph",
        "BPMNPlane_ProcessGraph",
        "Participant_ProcessGraph",
        "Collaboration_ProcessGraph",
        "LaneSet_ProcessGraph",
    }
    if not _unique(all_ids) or any(not _ID.fullmatch(item) for item in all_ids):
        _error("invalid_identifier", "All semantic IDs must be unique XML identifiers.")
    if reserved.intersection(all_ids) or set(all_ids).intersection(
        {f"{item}_di" for item in all_ids}
    ):
        _error("duplicate_bpmn_id", "A semantic ID collides with a generated BPMN ID.")
    if any(node.kind not in _KINDS for node in graph.nodes):
        _error("unsupported_node_kind", "ProcessGraph 1.1 contains an unsupported node kind.")
    subprocesses = {node.id for node in graph.nodes if node.kind == "sub_process"}
    scopes: dict[str | None, set[str]] = defaultdict(set)
    for node in graph.nodes:
        if node.scope_id is not None and node.scope_id not in subprocesses:
            _error(
                "invalid_scope", f"Node {node.id} references unknown subprocess {node.scope_id}."
            )
        if node.kind == "sub_process" and node.scope_id is not None:
            _error("nested_subprocess", f"Subprocess {node.id} must be in the main scope.")
        scopes[_scope_id(node)].add(node.id)
    if len(subprocesses) > 1 and any(
        node.scope_id in subprocesses and node.kind == "sub_process" for node in graph.nodes
    ):
        _error("nested_subprocess", "Nested subprocesses are unsupported.")
    if graph.lanes:
        if len(graph.lanes) < 2:
            _error("invalid_lanes", "A pool needs at least two lanes.")
        for node in graph.nodes:
            if node.scope_id is None and node.lane_id not in lanes:
                _error(
                    "invalid_lane_membership", f"Main-scope node {node.id} needs one valid lane."
                )
            if node.scope_id is not None and node.lane_id is not None:
                _error("invalid_lane_membership", f"Subprocess node {node.id} cannot have a lane.")
    elif any(node.lane_id is not None for node in graph.nodes):
        _error("invalid_lane_membership", "Lane references require lane definitions.")

    incoming: dict[str, list[ProcessGraphEdge]] = defaultdict(list)
    outgoing: dict[str, list[ProcessGraphEdge]] = defaultdict(list)
    for edge in graph.edges:
        if edge.kind != "sequence" or edge.source not in nodes or edge.target not in nodes:
            _error(
                "invalid_edge", f"Edge {edge.id} is not a valid sequence edge with known endpoints."
            )
        if nodes[edge.source].scope_id != nodes[edge.target].scope_id:
            _error("cross_scope_edge", f"Edge {edge.id} crosses a subprocess boundary.")
        incoming[edge.target].append(edge)
        outgoing[edge.source].append(edge)

    scope_order: dict[str | None, list[str]] = {}
    loop_return_ids: set[str] = set()
    for block_index, block in enumerate(graph.blocks):
        if block.scope_id not in scopes:
            _error("invalid_block_scope", f"Block {block.id} has an unknown scope.")
        members = block.member_node_ids
        if not _unique(members) or block.entry_id not in members or block.exit_id not in members:
            _error(
                "invalid_block_members",
                f"Block {block.id} needs unique members including both gateways.",
            )
        if any(item not in scopes[block.scope_id] for item in members):
            _error("invalid_block_members", f"Block {block.id} has a member outside its scope.")
        gateway_kind = {
            "xor": "xor_gateway",
            "and": "and_gateway",
            "or": "or_gateway",
            "loop": "xor_gateway",
        }[block.kind]
        if block.entry_id not in nodes or block.exit_id not in nodes:
            _error("invalid_block_gateways", f"Block {block.id} references an unknown gateway.")
        if nodes[block.entry_id].kind != gateway_kind or nodes[block.exit_id].kind != gateway_kind:
            _error(
                "invalid_block_gateways",
                f"Block {block.id} gateway kinds do not match {block.kind}.",
            )
        if block.kind == "loop":
            if (
                block.scope_id is not None
                or block.return_edge_id not in edges
                or block.exit_edge_id not in edges
            ):
                field = "scope_id" if block.scope_id is not None else (
                    "return_edge_id" if block.return_edge_id not in edges else "exit_edge_id"
                )
                _loop_error(
                    block_index, field,
                    "Loop must declare return and exit edges in the main scope.",
                )
            back = edges[block.return_edge_id]
            leaving = edges[block.exit_edge_id]
            if (
                back.source != block.exit_id
                or back.target != block.entry_id
                or leaving.source != block.exit_id
                or leaving.target in members
            ):
                field = "return_edge_id" if (
                    back.source != block.exit_id or back.target != block.entry_id
                ) else "exit_edge_id"
                _loop_error(block_index, field, "Loop has an invalid return or exit edge.")
            if (
                len(incoming[block.entry_id]) != 2
                or len(outgoing[block.entry_id]) != 1
                or len(incoming[block.exit_id]) != 1
                or len(outgoing[block.exit_id]) != 2
            ):
                _loop_error(
                    block_index,
                    "entry_id" if len(incoming[block.entry_id]) != 2 or len(outgoing[block.entry_id]) != 1 else "exit_id",
                    "Loop must have one first entry, one return, and one exit.",
                    entry_in_degree=len(incoming[block.entry_id]),
                    entry_out_degree=len(outgoing[block.entry_id]),
                    exit_in_degree=len(incoming[block.exit_id]),
                    exit_out_degree=len(outgoing[block.exit_id]),
                )
            if (
                back.is_default
                or leaving.is_default
                or not (back.condition or "").strip()
                or not (leaving.condition or "").strip()
            ):
                _error(
                    "invalid_loop_conditions",
                    f"Loop {block.id} needs explicit continue and exit conditions.",
                )
            loop_return_ids.add(back.id)
        elif block.return_edge_id is not None or block.exit_edge_id is not None:
            _error("invalid_block_fields", f"Branch block {block.id} cannot declare loop edges.")
    if len(loop_return_ids) != len([block for block in graph.blocks if block.kind == "loop"]):
        _error("invalid_loop", "Loop return edges must be distinct.")

    for scope, scope_nodes in scopes.items():
        scope_edges = [
            edge
            for edge in graph.edges
            if edge.source in scope_nodes and edge.id not in loop_return_ids
        ]
        try:
            scope_order[scope] = _order(scope_nodes, scope_edges)
        except ProcessGraphToBpmnError as exc:
            if exc.code == "undeclared_cycle":
                adjacency: dict[str, list[str]] = defaultdict(list)
                for edge in scope_edges:
                    adjacency[edge.source].append(edge.target)
                # Kahn's residual also contains downstream nodes. An edge is
                # actually on a cycle only if its target can reach its source.
                cycle_edges = [
                    edge for edge in scope_edges
                    if edge.source in _reachable(edge.target, adjacency)
                ]
                cycle_nodes = {item for edge in cycle_edges for item in (edge.source, edge.target)}
                exc.diagnostics = {
                    "cycle_node_indices": [i for i, node in enumerate(graph.nodes) if node.id in cycle_nodes],
                    "cycle_edge_indices": [i for i, edge in enumerate(graph.edges) if edge in cycle_edges],
                    "excluded_return_edge_indices": [i for i, edge in enumerate(graph.edges) if edge.id in loop_return_ids],
                }
            raise
        starts = [item for item in scope_nodes if nodes[item].kind == "start_event"]
        ends = [item for item in scope_nodes if nodes[item].kind == "end_event"]
        if len(starts) != 1 or len(ends) != 1:
            _error("invalid_scope_events", f"Scope {scope} requires exactly one start and one end.")
        forward: dict[str, list[str]] = defaultdict(list)
        backward: dict[str, list[str]] = defaultdict(list)
        for edge in scope_edges:
            forward[edge.source].append(edge.target)
            backward[edge.target].append(edge.source)
        if (
            _reachable(starts[0], forward) != scope_nodes
            or _reachable(ends[0], backward) != scope_nodes
        ):
            _error("disconnected_scope", f"Scope {scope} has nodes outside the start-to-end path.")
        for node_id in scope_nodes:
            node = nodes[node_id]
            inc, out = len(incoming[node_id]), len(outgoing[node_id])
            if node.kind == "start_event" and (inc, out) != (0, 1):
                _error("invalid_event_degree", f"Start {node_id} must have 0 in and 1 out.")
            if node.kind == "end_event" and (inc, out) != (1, 0):
                _error("invalid_event_degree", f"End {node_id} must have 1 in and 0 out.")
            if node.kind in {"activity", "sub_process"} and (inc, out) != (1, 1):
                _error("invalid_activity_degree", f"Activity {node_id} must have 1 in and 1 out.")
            if node.kind.endswith("gateway"):
                split = (inc, out) == (1, 2) or (inc == 1 and out > 2)
                merge = out == 1 and inc >= 2
                if not (split or merge):
                    _error("invalid_gateway_degree", f"Gateway {node_id} has invalid degree.")

    block_sets = {block.id: set(block.member_node_ids) for block in graph.blocks}
    for block in graph.blocks:
        members = block_sets[block.id]
        for other in graph.blocks:
            if other.id == block.id or other.scope_id != block.scope_id:
                continue
            overlap = members & block_sets[other.id]
            if overlap and not (members > block_sets[other.id] or block_sets[other.id] > members):
                _error(
                    "overlapping_blocks",
                    f"Blocks {block.id} and {other.id} overlap without strict nesting.",
                )
        if block.kind == "or" and any(
            other.id != block.id and block_sets[other.id] < members for other in graph.blocks
        ):
            _error("unsupported_combination", f"OR block {block.id} cannot contain another block.")
        if block.kind in {"or", "loop"} and any(
            block_sets[other.id] > members for other in graph.blocks
        ):
            _error("unsupported_combination", f"Block {block.id} cannot be nested.")
        if block.kind in {"xor", "and"} and any(
            nodes[item].kind == "sub_process" for item in members
        ):
            _error("unsupported_combination", f"Block {block.id} cannot contain a subprocess.")
        if block.kind == "loop" and any(
            other.kind != "xor" and block_sets[other.id] < members for other in graph.blocks
        ):
            _error("unsupported_combination", f"Loop {block.id} may contain only XOR.")
        if block.kind != "loop":
            ins = outgoing[block.entry_id]
            outs = incoming[block.exit_id]
            if len(ins) < 2 or len(outs) < 2:
                _error("invalid_block_branches", f"Block {block.id} needs at least two paths.")
            for edge in ins:
                if edge.target not in members:
                    _error("block_boundary", f"Block {block.id} has an exit before its merge.")
            for edge in outs:
                if edge.source not in members:
                    _error("block_boundary", f"Block {block.id} has an entry after its split.")
            branch_nodes: list[set[str]] = []
            within: dict[str, list[str]] = defaultdict(list)
            for edge in graph.edges:
                if edge.source in members and edge.target in members:
                    within[edge.source].append(edge.target)
            for edge in ins:
                visited: set[str] = set()
                pending = [edge.target]
                while pending:
                    current = pending.pop()
                    if current == block.exit_id or current in visited:
                        continue
                    visited.add(current)
                    pending.extend(within[current])
                if any(visited & other for other in branch_nodes):
                    _error(
                        "cross_branch_edge",
                        f"Block {block.id} branches join before their declared merge.",
                    )
                branch_nodes.append(visited)
        allowed_edges = (
            {block.return_edge_id, block.exit_edge_id} if block.kind == "loop" else set()
        )
        for edge in graph.edges:
            inside_source, inside_target = edge.source in members, edge.target in members
            if inside_source != inside_target and edge.id not in allowed_edges:
                if inside_target and edge.target != block.entry_id:
                    _error(
                        "block_boundary",
                        f"Edge {edge.id} enters block {block.id} outside its entry.",
                    )
                if inside_source and edge.source != block.exit_id:
                    _error(
                        "block_boundary", f"Edge {edge.id} leaves block {block.id} before its exit."
                    )
        forward = defaultdict(list)
        backward = defaultdict(list)
        for edge in graph.edges:
            if edge.source in members and edge.target in members and edge.id not in loop_return_ids:
                forward[edge.source].append(edge.target)
                backward[edge.target].append(edge.source)
        if (
            _reachable(block.entry_id, forward) != members
            or _reachable(block.exit_id, backward) != members
        ):
            _error(
                "invalid_block_members",
                f"Block {block.id} members do not match its entry-to-exit paths.",
            )
        if block.kind in {"and", "or"}:
            if any(nodes[item].kind == "sub_process" for item in members):
                _error("unsupported_combination", f"Block {block.id} cannot contain a subprocess.")
            if block.kind == "or" and any(
                nodes[item].kind.endswith("gateway")
                for item in members - {block.entry_id, block.exit_id}
            ):
                _error("unsupported_combination", f"OR {block.id} branches must be sequential.")

    for node in graph.nodes:
        if node.kind.endswith("gateway"):
            matches = [
                block for block in graph.blocks if node.id in {block.entry_id, block.exit_id}
            ]
            if len(matches) != 1:
                _error("unpaired_gateway", f"Gateway {node.id} needs exactly one block boundary.")
            block = matches[0]
            if node.id == block.entry_id and block.kind != "loop":
                exits = outgoing[node.id]
                if node.kind == "and_gateway":
                    invalid = next((edge for edge in exits if edge.condition or edge.is_default), None)
                    if invalid is not None:
                        _error(
                            "invalid_branch_conditions", f"AND {node.id} cannot have conditions.",
                            path=f"edges.{graph.edges.index(invalid)}.condition",
                        )
                else:
                    defaults = [edge for edge in exits if edge.is_default]
                    required = 1 if node.kind == "or_gateway" else None
                    if len(defaults) > 1 or (required is not None and len(defaults) != required):
                        _error(
                            "invalid_default_flow",
                            f"Gateway {node.id} has invalid default flow count.",
                        )
                    invalid = next((edge for edge in exits if (
                        (edge.condition or "").strip()
                        if edge.is_default
                        else not (edge.condition or "").strip()
                    )), None)
                    if invalid is not None:
                        _error(
                            "invalid_branch_conditions",
                            f"Gateway {node.id} has invalid condition text.",
                            path=f"edges.{graph.edges.index(invalid)}.condition",
                        )
    loop_edges = {
        item
        for block in graph.blocks
        if block.kind == "loop"
        for item in (block.return_edge_id, block.exit_edge_id)
    }
    for edge in graph.edges:
        if (
            edge.id not in loop_edges
            and edge.is_default
            and not any(
                block.entry_id == edge.source and block.kind in {"xor", "or"}
                for block in graph.blocks
            )
        ):
            _error("invalid_default_flow", f"Edge {edge.id} is not a branch default.")

    for block in graph.blocks:
        depth = 1 + sum(
            block_sets[block.id] < block_sets[other.id]
            for other in graph.blocks
            if other.scope_id == block.scope_id
        )
        if depth > 2:
            _error("unsupported_nesting", f"Block {block.id} exceeds two nesting levels.")
        if block.scope_id is not None and block.kind not in {"xor", "and"}:
            _error("unsupported_combination", f"Subprocess block {block.id} must be XOR or AND.")
    return scope_order


def _layout(graph: ProcessGraph, scope_order: dict[str | None, list[str]]) -> dict[str, Bounds]:
    nodes = {node.id: node for node in graph.nodes}
    return_edges = {block.return_edge_id for block in graph.blocks if block.kind == "loop"}
    layout: dict[str, Bounds] = {}
    rank_by_scope: dict[str | None, dict[str, int]] = {}
    for scope, order in scope_order.items():
        ranks: dict[str, int] = {}
        for node_id in order:
            predecessors = [
                edge.source
                for edge in graph.edges
                if edge.target == node_id and edge.id not in return_edges
            ]
            ranks[node_id] = max((ranks[item] + 1 for item in predecessors), default=0)
        rank_by_scope[scope] = ranks

    # Keep every branch on its own row across all ranks. A direct skip path stays
    # on the baseline; conditional work moves below it rather than under its edge.
    members = {block.id: set(block.member_node_ids) for block in graph.blocks}
    blocks = {block.id: block for block in graph.blocks}
    children: dict[str | None, list[str]] = defaultdict(list)
    for block in graph.blocks:
        containers = [other for other in graph.blocks
                      if other.scope_id == block.scope_id and members[block.id] < members[other.id]]
        parent = min(containers, key=lambda item: len(members[item.id])).id if containers else None
        children[parent].append(block.id)
    rows: dict[str, float] = {node.id: 0.0 for node in graph.nodes}

    def branch_members(block):
        adjacency: dict[str, list[str]] = defaultdict(list)
        for edge in graph.edges:
            if edge.source in members[block.id] and edge.target in members[block.id] and edge.id not in return_edges:
                adjacency[edge.source].append(edge.target)
        branches = []
        for edge in graph.edges:
            if edge.source != block.entry_id:
                continue
            seen: set[str] = set()
            pending = [edge.target]
            while pending:
                current = pending.pop()
                if current == block.exit_id or current in seen:
                    continue
                seen.add(current)
                pending.extend(adjacency[current])
            branches.append(seen)
        return sorted(branches, key=lambda items: (bool(items), min(items, default="")))

    def place_block(block_id: str, baseline: float) -> float:
        block = blocks[block_id]
        for item in members[block_id]:
            rows[item] = baseline
        if block.kind == "loop":
            return max((place_block(child, baseline) for child in children[block_id]), default=100.0)
        branches = branch_members(block)
        heights = []
        for branch in branches:
            nested = [child for child in children[block_id] if members[child] <= branch]
            child_height = max((place_block(child, 0.0) for child in nested), default=0.0)
            task_height = max((activity_size(nodes[item].label or "", text_scale=1.5)[1]
                               for item in branch if nodes[item].kind == "activity"), default=50.0)
            heights.append(max(child_height, task_height, 70.0))
        total = sum(heights) + 110 * (len(branches) - 1)
        cursor = -total / 2
        centers = []
        for height in heights:
            centers.append(cursor + height / 2)
            cursor += height + 110
        # A bypass goes straight from split to merge, with other work below it.
        shift = -centers[0] if branches and not branches[0] else 0.0
        extent = 50.0
        for branch, height, center in zip(branches, heights, centers):
            offset = center + shift
            for item in branch:
                rows[item] = baseline + offset
            for child in children[block_id]:
                if members[child] <= branch:
                    place_block(child, baseline + offset)
            extent = max(extent, abs(offset) + height / 2)
        return extent * 2

    for block_id in children[None]:
        place_block(block_id, 0.0)

    # Compute child geometry first, then reserve its full width in the parent rank.
    for scope in [*sorted(item for item in scope_order if item is not None), None]:
        ranks = rank_by_scope[scope]
        by_rank: dict[int, list[str]] = defaultdict(list)
        for node_id in scope_order[scope]:
            by_rank[ranks[node_id]].append(node_id)
        x = 100.0
        for rank in sorted(by_rank):
            items = by_rank[rank]
            for index, node_id in enumerate(sorted(items)):
                kind = nodes[node_id].kind
                if kind == "sub_process":
                    children = [layout[item.id] for item in graph.nodes if item.scope_id == node_id]
                    if not children:
                        _error("empty_subprocess", f"Subprocess {node_id} has no children.")
                    width = (
                        max(child.x + child.width for child in children)
                        - min(child.x for child in children)
                        + 100
                    )
                    height = (
                        max(child.y + child.height for child in children)
                        - min(child.y for child in children)
                        + 100
                    )
                else:
                    width, height = (
                        (36, 36)
                        if kind.endswith("event")
                        else (50, 50)
                        if kind.endswith("gateway")
                        else activity_size(nodes[node_id].label or "", text_scale=1.5)
                    )
                if scope is None and graph.lanes:
                    lane_index = next(
                        i for i, lane in enumerate(graph.lanes) if lane.id == nodes[node_id].lane_id
                    )
                    same_lane = sorted(
                        item for item in items if nodes[item].lane_id == nodes[node_id].lane_id
                    )
                    row = same_lane.index(node_id)
                    y = 180 + lane_index * 420 + row * max(130, height + 50) - height / 2
                else:
                    y = 260 + rows[node_id] - height / 2
                layout[node_id] = Bounds(x, y, width, height)
                if kind == "sub_process":
                    offset_x = x + 50 - min(child.x for child in children)
                    offset_y = y + 50 - min(child.y for child in children)
                    for child_node in graph.nodes:
                        if child_node.scope_id == node_id:
                            old = layout[child_node.id]
                            layout[child_node.id] = Bounds(
                                old.x + offset_x, old.y + offset_y, old.width, old.height
                            )
            x += max(layout[item].width for item in items) + 80
    return layout


def _waypoints(source: Bounds, target: Bounds, *, returning: bool, return_bottom: float | None = None,
               source_gateway: bool = False, target_gateway: bool = False) -> list[tuple[float, float]]:
    sx, sy = source.x + source.width, source.y + source.height / 2
    tx, ty = target.x, target.y + target.height / 2
    if returning:
        bottom = return_bottom or max(source.y + source.height, target.y + target.height) + 90
        sx, tx = source.x + source.width / 2, target.x + target.width / 2
        return [
            (sx, source.y + source.height), (sx, bottom),
            (tx, bottom), (tx, target.y + target.height),
        ]
    if sy == ty:
        return [(sx, sy), (tx, ty)]
    # Separate branch ports at the gateway itself, rather than drawing a shared
    # horizontal trunk that appears to split/join outside the BPMN gateway.
    if source_gateway:
        gx = source.x + source.width / 2
        gy = source.y if ty < sy else source.y + source.height
        return [(gx, gy), (gx, ty), (tx, ty)]
    if target_gateway:
        gx = target.x + target.width / 2
        gy = target.y if sy < ty else target.y + target.height
        return [(sx, sy), (gx, sy), (gx, gy)]
    middle = (sx + tx) / 2
    return [(sx, sy), (middle, sy), (middle, ty), (tx, ty)]


def _overlaps(first: Bounds, second: Bounds, padding: float = 8) -> bool:
    return (first.x < second.x + second.width + padding
            and first.x + first.width > second.x - padding
            and first.y < second.y + second.height + padding
            and first.y + first.height > second.y - padding)


def _label_bounds(text: str, points: list[tuple[float, float]],
                  occupied: list[Bounds], routes: list[list[tuple[float, float]]]) -> Bounds:
    measured = estimated_text_width(text) * 1.25
    width = min(240.0, max(140.0, measured + 24))
    height = 24.0 if measured <= width - 16 else 44.0
    segments = sorted(zip(points, points[1:]), key=lambda pair: (
        abs(pair[1][0] - pair[0][0]) + abs(pair[1][1] - pair[0][1])
    ), reverse=True)
    candidates = []
    for (x1, y1), (x2, y2) in segments:
        if y1 == y2:
            candidates.extend([((x1 + x2 - width) / 2, y1 - height - 12),
                               ((x1 + x2 - width) / 2, y1 + 12)])
        elif abs(y2 - y1) >= height + 30:
            candidates.extend([(x1 + 14, (y1 + y2 - height) / 2),
                               (x1 - width - 14, (y1 + y2 - height) / 2)])

    def clear(box: Bounds) -> bool:
        if any(_overlaps(box, other) for other in occupied):
            return False
        for route in routes:
            for (x1, y1), (x2, y2) in zip(route, route[1:]):
                segment = Bounds(min(x1, x2), min(y1, y2), abs(x2 - x1) or 1, abs(y2 - y1) or 1)
                if _overlaps(box, segment, 4):
                    return False
        return True

    for distance in range(0, 201, 20):
        for x, y in candidates:
            for dx, dy in (
                (0, -distance), (0, distance), (distance, 0), (-distance, 0),
                (distance, distance), (-distance, distance),
                (distance, -distance), (-distance, -distance),
            ):
                box = Bounds(x + dx, y + dy, width, height)
                if clear(box):
                    return box
    return Bounds(candidates[0][0], candidates[0][1] - 220, width, height)


def convert_v11(graph: ProcessGraph) -> str:
    """Validate and emit the supported 1.1 BPMN document atomically."""
    scope_order = _validate(graph)
    layout = _layout(graph, scope_order)
    nodes = {node.id: node for node in graph.nodes}
    returning = {block.return_edge_id for block in graph.blocks if block.kind == "loop"}
    return_bottom = {
        block.return_edge_id: max(layout[item].y + layout[item].height for item in block.member_node_ids) + 110
        for block in graph.blocks if block.kind == "loop"
    }
    routes = {
        edge.id: _waypoints(
            layout[edge.source], layout[edge.target], returning=edge.id in returning,
            return_bottom=return_bottom.get(edge.id),
            source_gateway=nodes[edge.source].kind.endswith("gateway"),
            target_gateway=nodes[edge.target].kind.endswith("gateway"),
        ) for edge in graph.edges
    }
    occupied = [bounds for node_id, bounds in layout.items() if nodes[node_id].kind != "sub_process"]
    definitions = ET.Element(
        _tag(BPMN_NS, "definitions"),
        {
            "id": "Definitions_ProcessGraph",
            "targetNamespace": "http://flowseek.local/process-graph",
        },
    )
    process = ET.SubElement(
        definitions,
        _tag(BPMN_NS, "process"),
        {"id": "Process_ProcessGraph", "isExecutable": "false"},
    )
    if graph.metadata.title:
        process.set("name", graph.metadata.title)
    parent: dict[str | None, ET.Element] = {None: process}
    for node in graph.nodes:
        if node.kind == "sub_process":
            parent[node.id] = ET.SubElement(
                process,
                _tag(BPMN_NS, "subProcess"),
                {"id": node.id, "name": node.label or node.id, "triggeredByEvent": "false"},
            )
    for node in graph.nodes:
        if node.kind == "sub_process":
            element = parent[node.id]
        else:
            attrs = {"id": node.id}
            if node.label:
                attrs["name"] = node.label
            element = ET.SubElement(parent[node.scope_id], _tag(BPMN_NS, _KINDS[node.kind]), attrs)
        documentation = node.attributes.get("generation_plan_documentation")
        if node.kind == "activity" and isinstance(documentation, str) and documentation.strip():
            ET.SubElement(element, _tag(BPMN_NS, "documentation")).text = documentation
        if node.kind.endswith("gateway"):
            defaults = [
                edge.id for edge in graph.edges if edge.source == node.id and edge.is_default
            ]
            if defaults:
                element.set("default", defaults[0])
        for edge in sorted(graph.edges, key=lambda item: item.id):
            if edge.target == node.id:
                ET.SubElement(element, _tag(BPMN_NS, "incoming")).text = edge.id
            if edge.source == node.id:
                ET.SubElement(element, _tag(BPMN_NS, "outgoing")).text = edge.id
    for edge in graph.edges:
        attrs = {"id": edge.id, "sourceRef": edge.source, "targetRef": edge.target}
        display = edge.condition or edge.label
        if display:
            attrs["name"] = display
        ET.SubElement(parent[nodes[edge.source].scope_id], _tag(BPMN_NS, "sequenceFlow"), attrs)
    plane_ref = "Process_ProcessGraph"
    if graph.lanes:
        collaboration = ET.SubElement(
            definitions, _tag(BPMN_NS, "collaboration"), {"id": "Collaboration_ProcessGraph"}
        )
        ET.SubElement(
            collaboration,
            _tag(BPMN_NS, "participant"),
            {"id": "Participant_ProcessGraph", "processRef": "Process_ProcessGraph"},
        )
        lane_set = ET.SubElement(process, _tag(BPMN_NS, "laneSet"), {"id": "LaneSet_ProcessGraph"})
        for lane in graph.lanes:
            lane_element = ET.SubElement(
                lane_set, _tag(BPMN_NS, "lane"), {"id": lane.id, "name": lane.name}
            )
            for node in graph.nodes:
                if node.scope_id is None and node.lane_id == lane.id:
                    ET.SubElement(lane_element, _tag(BPMN_NS, "flowNodeRef")).text = node.id
        plane_ref = "Collaboration_ProcessGraph"
    diagram = ET.SubElement(
        definitions, _tag(BPMNDI_NS, "BPMNDiagram"), {"id": "BPMNDiagram_ProcessGraph"}
    )
    plane = ET.SubElement(
        diagram,
        _tag(BPMNDI_NS, "BPMNPlane"),
        {"id": "BPMNPlane_ProcessGraph", "bpmnElement": plane_ref},
    )
    if graph.lanes:
        all_bounds = [layout[node.id] for node in graph.nodes if node.scope_id is None]
        left = min(item.x for item in all_bounds) - 70
        right = max(item.x + item.width for item in all_bounds) + 70
        top = min(item.y for item in all_bounds) - 70
        height = max(item.y + item.height for item in all_bounds) - top + 70
        ET.SubElement(
            ET.SubElement(
                plane,
                _tag(BPMNDI_NS, "BPMNShape"),
                {"id": "Participant_ProcessGraph_di", "bpmnElement": "Participant_ProcessGraph"},
            ),
            _tag(DC_NS, "Bounds"),
            {
                "x": str(left - 40),
                "y": str(top),
                "width": str(right - left + 40),
                "height": str(height),
            },
        )
        lane_height = height / len(graph.lanes)
        for index, lane in enumerate(graph.lanes):
            ET.SubElement(
                ET.SubElement(
                    plane,
                    _tag(BPMNDI_NS, "BPMNShape"),
                    {"id": f"{lane.id}_di", "bpmnElement": lane.id},
                ),
                _tag(DC_NS, "Bounds"),
                {
                    "x": str(left),
                    "y": str(top + index * lane_height),
                    "width": str(right - left),
                    "height": str(lane_height),
                },
            )
    for node in graph.nodes:
        attrs = {"id": f"{node.id}_di", "bpmnElement": node.id}
        if node.kind == "sub_process":
            attrs["isExpanded"] = "true"
        shape = ET.SubElement(plane, _tag(BPMNDI_NS, "BPMNShape"), attrs)
        b = layout[node.id]
        ET.SubElement(
            shape,
            _tag(DC_NS, "Bounds"),
            {"x": str(b.x), "y": str(b.y), "width": str(b.width), "height": str(b.height)},
        )
        if node.kind.endswith("event") and node.label:
            label = ET.SubElement(shape, _tag(BPMNDI_NS, "BPMNLabel"))
            ET.SubElement(
                label, _tag(DC_NS, "Bounds"),
                {"x": str(b.x + b.width / 2 - 48), "y": str(b.y + b.height + 8), "width": "96", "height": "26"},
            )
        if node.kind.endswith("gateway") and node.label:
            width = min(240.0, max(140.0, estimated_text_width(node.label) * 1.25 + 24))
            bounds = Bounds(b.x + b.width / 2 - width / 2, b.y - 56, width, 44)
            occupied.append(bounds)
            label = ET.SubElement(shape, _tag(BPMNDI_NS, "BPMNLabel"))
            ET.SubElement(label, _tag(DC_NS, "Bounds"), {
                "x": str(bounds.x), "y": str(bounds.y),
                "width": str(bounds.width), "height": str(bounds.height),
            })
    for edge in graph.edges:
        di_edge = ET.SubElement(
            plane, _tag(BPMNDI_NS, "BPMNEdge"), {"id": f"{edge.id}_di", "bpmnElement": edge.id}
        )
        points = routes[edge.id]
        for x, y in points:
            ET.SubElement(di_edge, _tag(DI_NS, "waypoint"), {"x": str(x), "y": str(y)})
        display = edge.condition or edge.label
        if display:
            bounds = _label_bounds(display, points, occupied, list(routes.values()))
            occupied.append(bounds)
            label = ET.SubElement(di_edge, _tag(BPMNDI_NS, "BPMNLabel"))
            ET.SubElement(
                label, _tag(DC_NS, "Bounds"),
                {"x": str(bounds.x), "y": str(bounds.y), "width": str(bounds.width), "height": str(bounds.height)},
            )
    return ET.tostring(definitions, encoding="utf-8", xml_declaration=True).decode("utf-8")
