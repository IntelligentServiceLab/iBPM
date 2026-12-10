"""Convert the supported ProcessGraph subset into complete BPMN XML."""

from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from app.schemas import ProcessGraph, ProcessGraphEdge, ProcessGraphNode

BPMN_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
DC_NS = "http://www.omg.org/spec/DD/20100524/DC"
DI_NS = "http://www.omg.org/spec/DD/20100524/DI"
_XML_ID = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
_SUPPORTED_NODE_KINDS = {"start_event", "end_event", "activity", "xor_gateway"}

ET.register_namespace("bpmn", BPMN_NS)
ET.register_namespace("bpmndi", BPMNDI_NS)
ET.register_namespace("dc", DC_NS)
ET.register_namespace("di", DI_NS)


class ProcessGraphToBpmnError(ValueError):
    """Raised when a ProcessGraph cannot be represented by the first adapter."""

    def __init__(self, code: str, message: str, *, path: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.path = path
        self.diagnostics: dict[str, list[int]] = {}


@dataclass(frozen=True)
class _Bounds:
    x: float
    y: float
    width: float
    height: float

    @property
    def left_center(self) -> tuple[float, float]:
        return self.x, self.y + self.height / 2

    @property
    def right_center(self) -> tuple[float, float]:
        return self.x + self.width, self.y + self.height / 2


def convert_process_graph_to_bpmn(graph: ProcessGraph) -> str:
    """Validate and convert one supported ProcessGraph into BPMN XML with DI."""

    if graph.schema_version == "1.1":
        from app.services.process_graph_to_bpmn_v11 import convert_v11

        return convert_v11(graph)
    nodes, edges, incoming, outgoing, order = _validate_graph(graph)
    bounds = _layout(nodes, incoming, order)
    return _build_xml(graph, nodes, edges, incoming, outgoing, bounds)


def _validate_graph(
    graph: ProcessGraph,
) -> tuple[
    dict[str, ProcessGraphNode],
    list[ProcessGraphEdge],
    dict[str, list[ProcessGraphEdge]],
    dict[str, list[ProcessGraphEdge]],
    list[str],
]:
    if graph.notation not in {"workflow_graph", "bpmn"}:
        raise ProcessGraphToBpmnError(
            "unsupported_notation",
            f"ProcessGraph notation {graph.notation} cannot be adapted to BPMN.",
        )
    if graph.groups:
        raise ProcessGraphToBpmnError(
            "unsupported_groups",
            "ProcessGraph groups, subprocesses, and lanes are not supported by this adapter.",
        )

    node_ids = [node.id for node in graph.nodes]
    edge_ids = [edge.id for edge in graph.edges]
    _reject_duplicates(node_ids, "duplicate_node_id", "node")
    _reject_duplicates(edge_ids, "duplicate_edge_id", "edge")
    for identifier in [*node_ids, *edge_ids]:
        if not _XML_ID.fullmatch(identifier):
            raise ProcessGraphToBpmnError(
                "invalid_bpmn_id",
                f"Identifier {identifier!r} is not a valid BPMN XML identifier.",
            )
    _reject_document_id_collisions(node_ids, edge_ids)

    nodes = {node.id: node for node in graph.nodes}
    for node in graph.nodes:
        if node.kind in {"and_gateway", "or_gateway"}:
            raise ProcessGraphToBpmnError(
                "unsupported_gateway",
                f"Gateway {node.id} uses unsupported kind {node.kind}.",
            )
        if node.kind not in _SUPPORTED_NODE_KINDS:
            raise ProcessGraphToBpmnError(
                "unsupported_node_kind",
                f"Node {node.id} uses unsupported kind {node.kind}.",
            )

    incoming: dict[str, list[ProcessGraphEdge]] = defaultdict(list)
    outgoing: dict[str, list[ProcessGraphEdge]] = defaultdict(list)
    for edge in graph.edges:
        if edge.kind != "sequence":
            raise ProcessGraphToBpmnError(
                "unsupported_edge_kind",
                f"Edge {edge.id} uses unsupported kind {edge.kind}.",
            )
        if edge.source not in nodes:
            raise ProcessGraphToBpmnError(
                "missing_edge_source",
                f"Edge {edge.id} references missing source node {edge.source}.",
            )
        if edge.target not in nodes:
            raise ProcessGraphToBpmnError(
                "missing_edge_target",
                f"Edge {edge.id} references missing target node {edge.target}.",
            )
        if edge.source == edge.target:
            raise ProcessGraphToBpmnError(
                "cycle_not_supported",
                f"Self-loop edge {edge.id} is not supported.",
            )
        outgoing[edge.source].append(edge)
        incoming[edge.target].append(edge)

    order = _topological_order(nodes, incoming, outgoing)
    starts = [node for node in graph.nodes if node.kind == "start_event"]
    ends = [node for node in graph.nodes if node.kind == "end_event"]
    if len(starts) != 1:
        raise ProcessGraphToBpmnError(
            "invalid_start_count",
            f"Exactly one start event is required; found {len(starts)}.",
        )
    if len(ends) != 1:
        raise ProcessGraphToBpmnError(
            "invalid_end_count",
            f"Exactly one end event is required; found {len(ends)}.",
        )

    for node in graph.nodes:
        in_degree = len(incoming[node.id])
        out_degree = len(outgoing[node.id])
        if node.kind == "start_event" and (in_degree != 0 or out_degree != 1):
            raise ProcessGraphToBpmnError(
                "invalid_start_relationship",
                f"Start event {node.id} must have zero incoming and one outgoing edge.",
            )
        if node.kind == "end_event" and (in_degree != 1 or out_degree != 0):
            raise ProcessGraphToBpmnError(
                "invalid_end_relationship",
                f"End event {node.id} must have one incoming and zero outgoing edges.",
            )
        if node.kind == "activity" and (in_degree != 1 or out_degree != 1):
            raise ProcessGraphToBpmnError(
                "invalid_activity_relationship",
                f"Activity {node.id} must have one incoming and one outgoing edge.",
            )
        if node.kind == "xor_gateway":
            is_split = in_degree == 1 and out_degree >= 2
            is_merge = in_degree >= 2 and out_degree == 1
            if not (is_split or is_merge):
                raise ProcessGraphToBpmnError(
                    "invalid_xor_relationship",
                    f"XOR gateway {node.id} must be a one-in/many-out split or many-in/one-out merge.",
                )

    start_id = starts[0].id
    end_id = ends[0].id
    reachable = _walk(start_id, outgoing, use_targets=True)
    reaching_end = _walk(end_id, incoming, use_targets=False)
    missing_from_start = sorted(set(nodes) - reachable)
    missing_to_end = sorted(set(nodes) - reaching_end)
    if missing_from_start or missing_to_end:
        details = []
        if missing_from_start:
            details.append(f"not reachable from start: {', '.join(missing_from_start)}")
        if missing_to_end:
            details.append(f"cannot reach end: {', '.join(missing_to_end)}")
        raise ProcessGraphToBpmnError("disconnected_graph", "; ".join(details))

    for edge_list in incoming.values():
        edge_list.sort(key=lambda item: item.id)
    for edge_list in outgoing.values():
        edge_list.sort(key=lambda item: item.id)
    return nodes, sorted(graph.edges, key=lambda item: item.id), incoming, outgoing, order


def _reject_duplicates(values: list[str], code: str, kind: str) -> None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            raise ProcessGraphToBpmnError(code, f"Duplicate {kind} identifier: {value}.")
        seen.add(value)


def _reject_document_id_collisions(node_ids: list[str], edge_ids: list[str]) -> None:
    semantic_ids = [*node_ids, *edge_ids]
    document_ids = [
        "Definitions_ProcessGraph",
        "Process_ProcessGraph",
        "BPMNDiagram_ProcessGraph",
        "BPMNPlane_ProcessGraph",
        *semantic_ids,
        *(f"{identifier}_di" for identifier in semantic_ids),
    ]
    seen: set[str] = set()
    for identifier in document_ids:
        if identifier in seen:
            raise ProcessGraphToBpmnError(
                "duplicate_bpmn_id",
                f"Identifier {identifier!r} collides with another BPMN or DI identifier.",
            )
        seen.add(identifier)


def _topological_order(
    nodes: dict[str, ProcessGraphNode],
    incoming: dict[str, list[ProcessGraphEdge]],
    outgoing: dict[str, list[ProcessGraphEdge]],
) -> list[str]:
    degrees = {node_id: len(incoming[node_id]) for node_id in nodes}
    ready = deque(sorted(node_id for node_id, degree in degrees.items() if degree == 0))
    order: list[str] = []
    while ready:
        node_id = ready.popleft()
        order.append(node_id)
        for edge in sorted(outgoing[node_id], key=lambda item: item.id):
            degrees[edge.target] -= 1
            if degrees[edge.target] == 0:
                ready.append(edge.target)
        ready = deque(sorted(ready))
    if len(order) != len(nodes):
        raise ProcessGraphToBpmnError(
            "cycle_not_supported",
            "ProcessGraph contains a cycle; loops are not supported by this adapter.",
        )
    return order


def _walk(
    start_id: str,
    adjacency: dict[str, list[ProcessGraphEdge]],
    *,
    use_targets: bool,
) -> set[str]:
    visited: set[str] = set()
    pending = [start_id]
    while pending:
        node_id = pending.pop()
        if node_id in visited:
            continue
        visited.add(node_id)
        for edge in adjacency[node_id]:
            pending.append(edge.target if use_targets else edge.source)
    return visited


def _layout(
    nodes: dict[str, ProcessGraphNode],
    incoming: dict[str, list[ProcessGraphEdge]],
    order: list[str],
) -> dict[str, _Bounds]:
    ranks: dict[str, int] = {}
    for node_id in order:
        ranks[node_id] = max(
            (ranks[edge.source] + 1 for edge in incoming[node_id]),
            default=0,
        )
    by_rank: dict[int, list[str]] = defaultdict(list)
    for node_id in order:
        by_rank[ranks[node_id]].append(node_id)

    result: dict[str, _Bounds] = {}
    for rank in sorted(by_rank):
        node_ids = sorted(by_rank[rank])
        count = len(node_ids)
        for index, node_id in enumerate(node_ids):
            width, height = _shape_size(nodes[node_id])
            center_y = 180.0 + (index - (count - 1) / 2) * 150.0
            result[node_id] = _Bounds(
                x=80.0 + rank * 190.0,
                y=center_y - height / 2,
                width=width,
                height=height,
            )
    return result


def _shape_size(node: ProcessGraphNode) -> tuple[float, float]:
    if node.kind in {"start_event", "end_event"}:
        return 36.0, 36.0
    if node.kind == "xor_gateway":
        return 50.0, 50.0
    return 110.0, 80.0


def _build_xml(
    graph: ProcessGraph,
    nodes: dict[str, ProcessGraphNode],
    edges: list[ProcessGraphEdge],
    incoming: dict[str, list[ProcessGraphEdge]],
    outgoing: dict[str, list[ProcessGraphEdge]],
    bounds: dict[str, _Bounds],
) -> str:
    definitions = ET.Element(
        _tag(BPMN_NS, "definitions"),
        {
            "id": "Definitions_ProcessGraph",
            "targetNamespace": "http://flowseek.local/process-graph",
        },
    )
    process_attributes = {"id": "Process_ProcessGraph", "isExecutable": "false"}
    if graph.metadata.title:
        process_attributes["name"] = graph.metadata.title
    process = ET.SubElement(definitions, _tag(BPMN_NS, "process"), process_attributes)

    element_names = {
        "start_event": "startEvent",
        "end_event": "endEvent",
        "activity": "task",
        "xor_gateway": "exclusiveGateway",
    }
    for node in graph.nodes:
        attributes = {"id": node.id}
        if node.label:
            attributes["name"] = node.label
        element = ET.SubElement(
            process,
            _tag(BPMN_NS, element_names[node.kind]),
            attributes,
        )
        for edge in incoming[node.id]:
            ET.SubElement(element, _tag(BPMN_NS, "incoming")).text = edge.id
        for edge in outgoing[node.id]:
            ET.SubElement(element, _tag(BPMN_NS, "outgoing")).text = edge.id

    for edge in edges:
        attributes = {
            "id": edge.id,
            "sourceRef": edge.source,
            "targetRef": edge.target,
        }
        if edge.label:
            attributes["name"] = edge.label
        ET.SubElement(process, _tag(BPMN_NS, "sequenceFlow"), attributes)

    diagram = ET.SubElement(
        definitions,
        _tag(BPMNDI_NS, "BPMNDiagram"),
        {"id": "BPMNDiagram_ProcessGraph"},
    )
    plane = ET.SubElement(
        diagram,
        _tag(BPMNDI_NS, "BPMNPlane"),
        {"id": "BPMNPlane_ProcessGraph", "bpmnElement": "Process_ProcessGraph"},
    )
    for node in graph.nodes:
        shape = ET.SubElement(
            plane,
            _tag(BPMNDI_NS, "BPMNShape"),
            {"id": f"{node.id}_di", "bpmnElement": node.id},
        )
        node_bounds = bounds[node.id]
        ET.SubElement(
            shape,
            _tag(DC_NS, "Bounds"),
            {
                "x": _number(node_bounds.x),
                "y": _number(node_bounds.y),
                "width": _number(node_bounds.width),
                "height": _number(node_bounds.height),
            },
        )

    for edge in edges:
        di_edge = ET.SubElement(
            plane,
            _tag(BPMNDI_NS, "BPMNEdge"),
            {"id": f"{edge.id}_di", "bpmnElement": edge.id},
        )
        for x, y in _edge_waypoints(bounds[edge.source], bounds[edge.target]):
            ET.SubElement(
                di_edge,
                _tag(DI_NS, "waypoint"),
                {"x": _number(x), "y": _number(y)},
            )

    return ET.tostring(definitions, encoding="utf-8", xml_declaration=True).decode("utf-8")


def _edge_waypoints(source: _Bounds, target: _Bounds) -> list[tuple[float, float]]:
    start = source.right_center
    end = target.left_center
    if start[1] == end[1]:
        return [start, end]
    midpoint_x = (start[0] + end[0]) / 2
    return [start, (midpoint_x, start[1]), (midpoint_x, end[1]), end]


def _tag(namespace: str, name: str) -> str:
    return f"{{{namespace}}}{name}"


def _number(value: float) -> str:
    return str(int(value)) if value.is_integer() else f"{value:.1f}"
