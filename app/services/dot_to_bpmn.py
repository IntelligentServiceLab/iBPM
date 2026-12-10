"""Deterministic conversion from the repository workflow DOT dialect to BPMN XML."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict, deque
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from xml.etree import ElementTree as ET

import pydot

from app.schemas import (
    DotConversionDiagnostic,
    DotConversionIssue,
    DotToBpmnReport,
    DotToBpmnResponse,
    ProcessRepresentation,
)
from app.services.bpmn_layout_text import activity_size, estimated_text_width, task_label_lines
from model2text.dot_utils import DotPreparationError, prepare_dot_preview

BPMN = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI = "http://www.omg.org/spec/BPMN/20100524/DI"
DC = "http://www.omg.org/spec/DD/20100524/DC"
DI = "http://www.omg.org/spec/DD/20100524/DI"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
FLOWSEEK = "https://flowseek.local/schema/conversion"
for prefix, uri in (
    ("bpmn", BPMN),
    ("bpmndi", BPMNDI),
    ("dc", DC),
    ("di", DI),
    ("xsi", XSI),
    ("flowseek", FLOWSEEK),
):
    ET.register_namespace(prefix, uri)


class DotToBpmnError(ValueError):
    """Raised when no complete and valid BPMN document can be produced."""

    def __init__(self, report: DotToBpmnReport) -> None:
        super().__init__(report.issues[0].message if report.issues else "DOT conversion failed")
        self.report = report


@dataclass(frozen=True)
class _Node:
    source_id: str
    kind: str
    label: str
    source_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Edge:
    source: str
    target: str
    label: str = ""
    condition: str = ""
    source_id: str = ""
    metadata: tuple[tuple[str, str], ...] = ()
    source_index: int = 0

    @property
    def source_key(self) -> str:
        return f"{self.source}->{self.target}"


_Bounds = tuple[float, float, float, float]


@dataclass(frozen=True)
class _Port:
    point: tuple[float, float]
    direction: tuple[int, int]

    def stub(self, distance: float = 24.0) -> tuple[float, float]:
        x, y = self.point
        dx, dy = self.direction
        return x + dx * distance, y + dy * distance


@dataclass(frozen=True)
class _LayoutMetadata:
    """Ephemeral layout hints derived from the immutable source graph."""

    gateway_chain_edges: frozenset[int]
    paired_gateway_ids: frozenset[str]


@dataclass(frozen=True)
class _GatewayCollapse:
    join_source_id: str
    split_source_id: str
    merged_source_id: str
    derived_id: str
    removed_edge_index: int


@dataclass(frozen=True)
class _NormalizedGraph:
    nodes: tuple[_Node, ...]
    edges: tuple[_Edge, ...]
    source_to_node: dict[str, str]
    derived_id_mapping: dict[str, str]
    source_id_mapping: dict[str, str]
    collapses: tuple[_GatewayCollapse, ...]


def _clean(value: str | None) -> str:
    if value is None:
        return ""
    value = str(value).strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]
    return value.replace(r"\n", " ").replace(r"\"", '"').strip()


def _stable_id(prefix: str, source_id: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_]", "_", source_id).strip("_") or "node"
    if slug[0].isdigit():
        slug = f"n_{slug}"
    digest = hashlib.sha1(source_id.encode("utf-8")).hexdigest()[:8]
    return f"{prefix}_{slug[:80]}_{digest}"


def _node_kind(source_id: str, attributes: dict[str, str]) -> str | None:
    upper = source_id.upper()
    label = _clean(attributes.get("label")).upper()
    shape = _clean(attributes.get("shape")).lower()
    if upper == "START_NODE" or shape == "circle":
        return "startEvent"
    if upper == "END_NODE" or shape == "doublecircle":
        return "endEvent"
    if re.search(r"(?:^|_)AND_(?:SPLIT|JOIN|GATEWAY)(?:_|$)", upper) or label == "+":
        return "parallelGateway"
    if re.search(r"(?:^|_)XOR_(?:SPLIT|JOIN|GATEWAY)(?:_|$)", upper) or label == "X":
        return "exclusiveGateway"
    if re.search(r"(?:^|_)OR_(?:SPLIT|JOIN|GATEWAY)(?:_|$)", upper) or label == "O":
        return "inclusiveGateway"
    if shape == "diamond":
        return "exclusiveGateway"
    if shape in {"", "ellipse", "box", "rect", "rectangle"}:
        return "task"
    return None


def _all_graphs(graph: pydot.Dot) -> list[pydot.Graph]:
    result: list[pydot.Graph] = [graph]
    for subgraph in graph.get_subgraphs():
        result.extend(_all_graphs(subgraph))
    return result


class DotToBpmnConverter:
    """Convert one bounded DOT workflow into validated, editable BPMN XML."""

    adapter_name = "dot_to_bpmn_v2"

    def __init__(self, max_bytes: int = 2_000_000) -> None:
        self.max_bytes = max_bytes

    def convert(self, filename: str, content: str) -> DotToBpmnResponse:
        checksum = hashlib.sha256(content.encode("utf-8")).hexdigest()
        source = ProcessRepresentation(format="dot", content=content)
        if Path(filename).suffix.lower() not in {".dot", ".gv"}:
            return self._failed(
                filename,
                source,
                checksum,
                "invalid_extension",
                "Only .dot and .gv files are supported",
            )
        try:
            prepared = prepare_dot_preview(content, max_bytes=self.max_bytes)
            parsed = pydot.graph_from_dot_data(prepared)
        except (DotPreparationError, UnicodeError, TypeError, ValueError) as exc:
            return self._failed(filename, source, checksum, "invalid_dot", str(exc))
        if not parsed:
            return self._failed(
                filename, source, checksum, "invalid_dot", "DOT parser returned no graph"
            )

        graph = parsed[0]
        raw_nodes: dict[str, dict[str, str]] = {}
        raw_edges: list[_Edge] = []
        def collect(current: pydot.Graph, inherited: dict[str, str]) -> None:
            defaults = dict(inherited)
            objects = [*current.get_nodes(), *current.get_edges(), *current.get_subgraphs()]
            for item in sorted(objects, key=lambda obj: obj.get_sequence()):
                if isinstance(item, pydot.Subgraph):
                    collect(item, defaults)
                    continue
                if isinstance(item, pydot.Edge):
                    for endpoint in (item.get_source(), item.get_destination()):
                        raw_nodes.setdefault(_clean(endpoint), dict(defaults))
                    continue
                node_id = _clean(item.get_name())
                if node_id == "node":
                    defaults.update({key: _clean(value) for key, value in item.get_attributes().items()})
                    continue
                if not node_id or node_id in {"node", "graph", "edge", "\\n"}:
                    continue
                attrs = raw_nodes.setdefault(node_id, dict(defaults))
                attrs.update({
                    key: _clean(value) for key, value in item.get_attributes().items()
                })
        collect(graph, {})
        for current in _all_graphs(graph):
            for edge in current.get_edges():
                edge_attributes = {
                    key: _clean(value) for key, value in edge.get_attributes().items()
                }
                raw_edges.append(
                    _Edge(
                        source=_clean(edge.get_source()),
                        target=_clean(edge.get_destination()),
                        label=edge_attributes.get("label", ""),
                        condition=edge_attributes.get("condition", ""),
                        source_id=edge_attributes.get("id", ""),
                        metadata=tuple(
                            sorted(
                                (key, value)
                                for key, value in edge_attributes.items()
                                if key not in {"id", "label", "condition"} and value
                            )
                        ),
                        source_index=len(raw_edges) + 1,
                    )
                )

        for edge in raw_edges:
            if edge.source not in raw_nodes or edge.target not in raw_nodes:
                missing = edge.source if edge.source not in raw_nodes else edge.target
                return self._failed(
                    filename,
                    source,
                    checksum,
                    "dangling_edge",
                    f"Edge references unknown node: {missing}",
                    missing,
                )

        nodes: list[_Node] = []
        warnings: list[DotConversionIssue] = []
        for source_id in sorted(raw_nodes):
            attrs = raw_nodes[source_id]
            kind = _node_kind(source_id, attrs)
            if kind is None:
                return self._failed(
                    filename,
                    source,
                    checksum,
                    "unknown_shape",
                    f"Unsupported DOT node shape for {source_id}",
                    source_id,
                )
            label = _clean(attrs.get("label"))
            if kind == "task" and not label:
                label = source_id
            if kind.endswith("Gateway") and label in {"+", "O", "X"}:
                label = ""
            nodes.append(_Node(source_id, kind, label))

        if not nodes:
            return self._failed(
                filename, source, checksum, "empty_graph", "DOT graph contains no workflow nodes"
            )
        starts = [node for node in nodes if node.kind == "startEvent"]
        ends = [node for node in nodes if node.kind == "endEvent"]
        if not starts or not ends:
            return self._failed(
                filename,
                source,
                checksum,
                "missing_boundary_event",
                "Workflow requires START_NODE and END_NODE",
            )

        reachable = self._reachable(starts, raw_edges)
        unreachable = sorted(set(raw_nodes) - reachable)
        if unreachable:
            warnings.append(
                DotConversionIssue(
                    code="unreachable_node",
                    message=f"{len(unreachable)} node(s) are unreachable from a start event",
                    node_id=unreachable[0],
                )
            )

        source_id_mapping = {
            node.source_id: _stable_id("Node", node.source_id) for node in nodes
        }
        diagnostics = self._validate_source(nodes, raw_edges, source_id_mapping)
        diagnostics.extend(
            DotConversionDiagnostic(
                code="unreachable_node",
                severity="warning",
                message=f"Source node is unreachable from a start event: {node_id}",
                source_element_ids=[node_id],
                derived_element_ids=[source_id_mapping[node_id]],
            )
            for node_id in unreachable
        )
        source_errors = [item for item in diagnostics if item.severity == "error"]
        if source_errors:
            return self._semantic_failure(filename, source, checksum, diagnostics)
        normalized = self._normalize_gateways(nodes, raw_edges)
        diagnostics.extend(
            DotConversionDiagnostic(
                code="collapsed_equivalent_gateway_pair",
                severity="warning",
                message="Equivalent adjacent join and split gateways were collapsed.",
                source_element_ids=[collapse.join_source_id, collapse.split_source_id],
                derived_element_ids=[collapse.derived_id],
            )
            for collapse in normalized.collapses
        )
        diagnostics.extend(self._validate_normalization(nodes, raw_edges, normalized))
        if any(item.severity == "error" for item in diagnostics):
            return self._semantic_failure(filename, source, checksum, diagnostics)
        normalized_nodes = list(normalized.nodes)
        normalized_edges = list(normalized.edges)
        normalized_starts = [
            node for node in normalized_nodes if node.kind == "startEvent"
        ]
        xml = self._build_xml(
            filename,
            normalized_nodes,
            normalized_edges,
            normalized.derived_id_mapping,
            checksum,
        )
        try:
            ET.fromstring(xml)
        except ET.ParseError as exc:  # pragma: no cover - defensive invariant
            return self._failed(filename, source, checksum, "invalid_bpmn_xml", str(exc))
        diagnostics.extend(
            self._validate_serialized(
                xml,
                normalized_nodes,
                normalized_edges,
                normalized.derived_id_mapping,
                normalized_starts,
                source_nodes=nodes,
                source_edges=raw_edges,
                source_to_node=normalized.source_to_node,
            )
        )
        validation_errors = [item for item in diagnostics if item.severity == "error"]
        if validation_errors:
            return self._semantic_failure(filename, source, checksum, diagnostics)
        warnings.extend(
            DotConversionIssue(
                code=item.code,
                message=item.message,
                node_id=item.source_element_ids[0] if item.source_element_ids else None,
            )
            for item in diagnostics
            if item.severity == "warning"
            and item.code
            not in {"unreachable_node", "collapsed_equivalent_gateway_pair"}
        )
        has_warnings = any(
            item.severity == "warning"
            and item.code != "collapsed_equivalent_gateway_pair"
            for item in diagnostics
        )
        report = DotToBpmnReport(
            status="passed",
            adapter=self.adapter_name,
            semantic_validation_status=("passed_with_warnings" if has_warnings else "passed"),
            source_checksum=checksum,
            id_mapping=normalized.source_id_mapping,
            warnings=warnings,
            diagnostics=diagnostics,
            node_count=len(normalized_nodes),
            edge_count=len(normalized_edges),
        )
        return DotToBpmnResponse(
            filename=filename,
            source_representation=source,
            editor_representation=ProcessRepresentation(format="bpmn_xml", content=xml),
            conversion=report,
        )

    @staticmethod
    def _reachable(starts: list[_Node], edges: list[_Edge]) -> set[str]:
        adjacency: dict[str, list[str]] = defaultdict(list)
        for edge in edges:
            adjacency[edge.source].append(edge.target)
        seen = {node.source_id for node in starts}
        queue = deque(seen)
        while queue:
            for target in adjacency[queue.popleft()]:
                if target not in seen:
                    seen.add(target)
                    queue.append(target)
        return seen

    @staticmethod
    def _ranks(nodes: list[_Node], edges: list[_Edge]) -> dict[str, int]:
        """Assign ranks on the DAG formed by strongly connected components."""

        node_ids = sorted(node.source_id for node in nodes)
        adjacency: dict[str, list[str]] = defaultdict(list)
        for edge in edges:
            adjacency[edge.source].append(edge.target)
        for targets in adjacency.values():
            targets.sort()

        index = 0
        stack: list[str] = []
        on_stack: set[str] = set()
        indexes: dict[str, int] = {}
        lowlinks: dict[str, int] = {}
        components: list[list[str]] = []

        def visit(node_id: str) -> None:
            nonlocal index
            indexes[node_id] = index
            lowlinks[node_id] = index
            index += 1
            stack.append(node_id)
            on_stack.add(node_id)
            for target in adjacency[node_id]:
                if target not in indexes:
                    visit(target)
                    lowlinks[node_id] = min(lowlinks[node_id], lowlinks[target])
                elif target in on_stack:
                    lowlinks[node_id] = min(lowlinks[node_id], indexes[target])
            if lowlinks[node_id] != indexes[node_id]:
                return
            component: list[str] = []
            while stack:
                current = stack.pop()
                on_stack.remove(current)
                component.append(current)
                if current == node_id:
                    break
            components.append(sorted(component))

        for node_id in node_ids:
            if node_id not in indexes:
                visit(node_id)

        component_of = {
            node_id: component_index
            for component_index, component in enumerate(components)
            for node_id in component
        }
        component_edges: dict[int, set[int]] = defaultdict(set)
        indegree = {component_index: 0 for component_index in range(len(components))}
        for edge in edges:
            source_component = component_of[edge.source]
            target_component = component_of[edge.target]
            if source_component == target_component or target_component in component_edges[source_component]:
                continue
            component_edges[source_component].add(target_component)
            indegree[target_component] += 1

        component_rank = {component_index: 0 for component_index in indegree}
        queue = deque(sorted(index for index, degree in indegree.items() if degree == 0))
        while queue:
            source_component = queue.popleft()
            for target_component in sorted(component_edges[source_component]):
                component_rank[target_component] = max(
                    component_rank[target_component], component_rank[source_component] + 1
                )
                indegree[target_component] -= 1
                if indegree[target_component] == 0:
                    queue.append(target_component)
        return {node_id: component_rank[component_of[node_id]] for node_id in node_ids}

    @staticmethod
    def _ordered_layers(
        nodes: list[_Node],
        edges: list[_Edge],
        ranks: dict[str, int],
    ) -> dict[int, list[_Node]]:
        """Reduce avoidable crossings with deterministic barycentric sweeps."""

        layers: dict[int, list[_Node]] = defaultdict(list)
        for node in nodes:
            layers[ranks[node.source_id]].append(node)
        source_order = {node.source_id: len(nodes) for node in nodes}
        for index, edge in enumerate(edges):
            source_order[edge.source] = min(source_order[edge.source], index)
            source_order[edge.target] = min(source_order[edge.target], index)
        for layer in layers.values():
            layer.sort(key=lambda node: (source_order[node.source_id], node.source_id))

        predecessors: dict[str, list[str]] = defaultdict(list)
        successors: dict[str, list[str]] = defaultdict(list)
        for edge in edges:
            predecessors[edge.target].append(edge.source)
            successors[edge.source].append(edge.target)

        def positions() -> dict[str, float]:
            return {
                node.source_id: float(index)
                for layer in layers.values()
                for index, node in enumerate(layer)
            }

        def reorder(rank: int, neighbors: dict[str, list[str]], current: dict[str, float]) -> None:
            def key(node: _Node) -> tuple[float, int, str]:
                connected = [current[item] for item in neighbors[node.source_id] if item in current]
                barycenter = sum(connected) / len(connected) if connected else current[node.source_id]
                return barycenter, source_order[node.source_id], node.source_id

            layers[rank].sort(key=key)

        ordered_ranks = sorted(layers)
        for _ in range(6):
            current = positions()
            for rank in ordered_ranks[1:]:
                reorder(rank, predecessors, current)
                current = positions()
            for rank in reversed(ordered_ranks[:-1]):
                reorder(rank, successors, current)
                current = positions()
        return dict(layers)

    @staticmethod
    def _estimated_text_width(value: str) -> float:
        """Approximate bpmn-js' 12px Arial labels without a font dependency."""
        return estimated_text_width(value)

    @classmethod
    def _task_label_lines(cls, label: str) -> tuple[str, ...]:
        """Choose a stable, balanced two/three-line layout for long task labels."""
        return task_label_lines(label)

    @classmethod
    def _node_size(cls, node: _Node) -> tuple[float, float]:
        if node.kind.endswith("Event"):
            return 36.0, 36.0
        if node.kind.endswith("Gateway"):
            return 50.0, 50.0
        return activity_size(node.label)

    @staticmethod
    def _gateway_identity(source_id: str) -> tuple[str, str, str] | None:
        match = re.match(r"^(AND|OR|XOR)_(SPLIT|JOIN)(.*)$", source_id.upper())
        if not match:
            return None
        family, role, suffix = match.groups()
        return family, role.lower(), suffix

    @classmethod
    def _gateway_pairs(
        cls, nodes: list[_Node], edges: list[_Edge]
    ) -> dict[str, tuple[_Node, _Node]]:
        by_suffix: dict[str, dict[str, list[_Node]]] = defaultdict(
            lambda: defaultdict(list)
        )
        for node in nodes:
            identity = cls._gateway_identity(node.source_id)
            if identity is not None:
                _, role, suffix = identity
                by_suffix[suffix][role].append(node)
        adjacency: dict[str, list[str]] = defaultdict(list)
        for edge in edges:
            adjacency[edge.source].append(edge.target)

        def reaches(source: str, target: str) -> bool:
            seen = {source}
            queue = deque([source])
            while queue:
                current = queue.popleft()
                if current == target:
                    return True
                for next_id in adjacency[current]:
                    if next_id not in seen:
                        seen.add(next_id)
                        queue.append(next_id)
            return False

        result: dict[str, tuple[_Node, _Node]] = {}
        for suffix, roles in by_suffix.items():
            splits = roles.get("split", [])
            joins = roles.get("join", [])
            if len(splits) != 1 or len(joins) != 1:
                continue
            split, join = splits[0], joins[0]
            if split.kind == join.kind and reaches(split.source_id, join.source_id):
                result[suffix] = (split, join)
        return result

    @staticmethod
    def _flow_id(edge: _Edge, fallback_index: int) -> str:
        index = edge.source_index or fallback_index
        return _stable_id("Flow", f"{index}:{edge.source}->{edge.target}")

    @staticmethod
    def _tracked_source_id(node: _Node) -> str:
        return "|".join(node.source_ids or (node.source_id,))

    @staticmethod
    def _tracked_source_ids(node: _Node) -> str | None:
        if not node.source_ids:
            return None
        return json.dumps(node.source_ids, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def _normalize_gateways(
        cls,
        nodes: list[_Node],
        edges: list[_Edge],
    ) -> _NormalizedGraph:
        """Collapse only proven-equivalent, same-family join-to-split chains."""
        node_by_id = {node.source_id: node for node in nodes}
        incoming: dict[str, list[tuple[int, _Edge]]] = defaultdict(list)
        outgoing: dict[str, list[tuple[int, _Edge]]] = defaultdict(list)
        for index, edge in enumerate(edges):
            incoming[edge.target].append((index, edge))
            outgoing[edge.source].append((index, edge))

        paired_gateway_ids = {
            node.source_id
            for pair in cls._gateway_pairs(nodes, edges).values()
            for node in pair
        }
        collapses: list[_GatewayCollapse] = []
        collapsed_sources: set[str] = set()
        removed_edge_indexes: set[int] = set()
        source_to_node = {node.source_id: node.source_id for node in nodes}
        merged_nodes: dict[str, _Node] = {}

        for index, edge in enumerate(edges):
            join = node_by_id[edge.source]
            split = node_by_id[edge.target]
            join_identity = cls._gateway_identity(join.source_id)
            split_identity = cls._gateway_identity(split.source_id)
            if join_identity is None or split_identity is None:
                continue
            join_family, join_role, join_suffix = join_identity
            split_family, split_role, split_suffix = split_identity
            if (
                join_role != "join"
                or split_role != "split"
                or join_family != split_family
                or join.kind != split.kind
                or join_suffix == split_suffix
                or join.source_id not in paired_gateway_ids
                or split.source_id not in paired_gateway_ids
                or join.source_id in collapsed_sources
                or split.source_id in collapsed_sources
            ):
                continue
            direct_edges = [
                item
                for item in edges
                if item.source == join.source_id and item.target == split.source_id
            ]
            incident_edges = [
                item for _, item in (*incoming[join.source_id], *outgoing[split.source_id])
            ]
            has_default_flow = any(
                key.lower() == "default"
                for item in incident_edges
                for key, _ in item.metadata
            )
            if (
                len(direct_edges) != 1
                or len(outgoing[join.source_id]) != 1
                or len(incoming[split.source_id]) != 1
                or edge.label
                or edge.condition
                or edge.source_id
                or edge.metadata
                or has_default_flow
                or join.label != split.label
            ):
                continue

            merged_source_id = f"{join.source_id}__MIXED__{split.source_id}"
            derived_id = _stable_id(
                "Node", f"{join.source_id}|{split.source_id}"
            )
            merged_nodes[merged_source_id] = _Node(
                source_id=merged_source_id,
                kind=join.kind,
                label=join.label,
                source_ids=(join.source_id, split.source_id),
            )
            source_to_node[join.source_id] = merged_source_id
            source_to_node[split.source_id] = merged_source_id
            collapsed_sources.update((join.source_id, split.source_id))
            removed_edge_indexes.add(index)
            collapses.append(
                _GatewayCollapse(
                    join_source_id=join.source_id,
                    split_source_id=split.source_id,
                    merged_source_id=merged_source_id,
                    derived_id=derived_id,
                    removed_edge_index=edge.source_index or index + 1,
                )
            )

        normalized_nodes: list[_Node] = []
        emitted_merged: set[str] = set()
        for node in nodes:
            normalized_id = source_to_node[node.source_id]
            if normalized_id == node.source_id:
                normalized_nodes.append(node)
            elif normalized_id not in emitted_merged:
                normalized_nodes.append(merged_nodes[normalized_id])
                emitted_merged.add(normalized_id)

        normalized_edges = tuple(
            _Edge(
                source=source_to_node[edge.source],
                target=source_to_node[edge.target],
                label=edge.label,
                condition=edge.condition,
                source_id=edge.source_id,
                metadata=edge.metadata,
                source_index=edge.source_index or index + 1,
            )
            for index, edge in enumerate(edges)
            if index not in removed_edge_indexes
        )
        derived_id_mapping = {
            node.source_id: (
                next(
                    collapse.derived_id
                    for collapse in collapses
                    if collapse.merged_source_id == node.source_id
                )
                if node.source_ids
                else _stable_id("Node", node.source_id)
            )
            for node in normalized_nodes
        }
        source_id_mapping = {
            source_id: derived_id_mapping[normalized_id]
            for source_id, normalized_id in source_to_node.items()
        }
        return _NormalizedGraph(
            nodes=tuple(normalized_nodes),
            edges=normalized_edges,
            source_to_node=source_to_node,
            derived_id_mapping=derived_id_mapping,
            source_id_mapping=source_id_mapping,
            collapses=tuple(collapses),
        )

    @classmethod
    def _validate_normalization(
        cls,
        source_nodes: list[_Node],
        source_edges: list[_Edge],
        normalized: _NormalizedGraph,
    ) -> list[DotConversionDiagnostic]:
        collapse_pairs = {
            frozenset((item.join_source_id, item.split_source_id))
            for item in normalized.collapses
        }
        mapped_groups: dict[str, set[str]] = defaultdict(set)
        for source_id, derived_id in normalized.source_id_mapping.items():
            mapped_groups[derived_id].add(source_id)
        unexpected_groups = [
            group
            for group in mapped_groups.values()
            if len(group) > 1 and frozenset(group) not in collapse_pairs
        ]
        removed_indexes = {item.removed_edge_index for item in normalized.collapses}
        removed_edges = {
            edge.source_index or index: edge
            for index, edge in enumerate(source_edges, 1)
            if (edge.source_index or index) in removed_indexes
        }
        valid = (
            len(normalized.nodes) == len(source_nodes) - len(normalized.collapses)
            and len(normalized.edges) == len(source_edges) - len(normalized.collapses)
            and len(removed_edges) == len(normalized.collapses)
            and not unexpected_groups
            and set(normalized.source_to_node)
            == {node.source_id for node in source_nodes}
        )
        for collapse in normalized.collapses:
            removed = removed_edges.get(collapse.removed_edge_index)
            merged = next(
                (node for node in normalized.nodes if node.source_id == collapse.merged_source_id),
                None,
            )
            valid = valid and bool(
                removed is not None
                and removed.source == collapse.join_source_id
                and removed.target == collapse.split_source_id
                and not removed.label
                and not removed.condition
                and not removed.source_id
                and not removed.metadata
                and merged is not None
                and merged.source_ids
                == (collapse.join_source_id, collapse.split_source_id)
                and normalized.source_id_mapping[collapse.join_source_id]
                == collapse.derived_id
                == normalized.source_id_mapping[collapse.split_source_id]
            )
        if valid:
            return []
        return [
            DotConversionDiagnostic(
                code="structural_preservation_failed",
                severity="error",
                message="The recorded gateway normalization does not exactly explain graph reduction.",
                source_element_ids=sorted(normalized.source_id_mapping),
                derived_element_ids=sorted(set(normalized.source_id_mapping.values())),
            )
        ]

    @classmethod
    def _layout_metadata(cls, nodes: list[_Node], edges: list[_Edge]) -> _LayoutMetadata:
        node_by_id = {node.source_id: node for node in nodes}
        gateway_chain_edges: set[int] = set()
        for index, edge in enumerate(edges):
            source = node_by_id[edge.source]
            target = node_by_id[edge.target]
            source_identity = cls._gateway_identity(source.source_id)
            target_identity = cls._gateway_identity(target.source_id)
            if (
                source.kind.endswith("Gateway")
                and target.kind.endswith("Gateway")
                and source_identity is not None
                and target_identity is not None
                and source_identity[1] == "join"
                and target_identity[1] in {"join", "split"}
            ):
                gateway_chain_edges.add(index)
        gateway_pairs = cls._gateway_pairs(nodes, edges)
        return _LayoutMetadata(
            gateway_chain_edges=frozenset(gateway_chain_edges),
            paired_gateway_ids=frozenset(
                node.source_id for pair in gateway_pairs.values() for node in pair
            ),
        )

    @staticmethod
    def _align_gateway_axes(
        positions: dict[str, _Bounds],
        edges: list[_Edge],
        metadata: _LayoutMetadata,
        center_y: float,
        row_gap: float,
    ) -> None:
        """Center paired regions and direct gateway chains without merging nodes."""

        adjacency: dict[str, set[str]] = defaultdict(set)
        for edge_index in metadata.gateway_chain_edges:
            edge = edges[edge_index]
            adjacency[edge.source].add(edge.target)
            adjacency[edge.target].add(edge.source)
        for node_id in metadata.paired_gateway_ids:
            adjacency.setdefault(node_id, set())

        seen: set[str] = set()
        for start in sorted(adjacency):
            if start in seen:
                continue
            component: list[str] = []
            queue = deque([start])
            seen.add(start)
            while queue:
                current = queue.popleft()
                component.append(current)
                for neighbor in sorted(adjacency[current]):
                    if neighbor not in seen:
                        seen.add(neighbor)
                        queue.append(neighbor)

            candidates = [center_y + offset * row_gap for offset in (0, -1, 1, -2, 2)]
            for axis_y in candidates:
                proposed = {
                    node_id: (
                        positions[node_id][0],
                        axis_y - positions[node_id][3] / 2,
                        positions[node_id][2],
                        positions[node_id][3],
                    )
                    for node_id in component
                }
                if all(
                    not (
                        first[0] < second[0] + second[2]
                        and second[0] < first[0] + first[2]
                        and first[1] < second[1] + second[3]
                        and second[1] < first[1] + first[3]
                    )
                    for node_id, first in proposed.items()
                    for other_id, second in positions.items()
                    if other_id not in component
                ):
                    positions.update(proposed)
                    break

    @classmethod
    def _align_linear_branch_continuations(
        cls,
        nodes: list[_Node],
        edges: list[_Edge],
        positions: dict[str, _Bounds],
    ) -> None:
        """Keep an unambiguous branch continuation in its established swimlane."""
        incoming: dict[str, list[str]] = defaultdict(list)
        outgoing: dict[str, list[str]] = defaultdict(list)
        column_sizes: dict[float, int] = defaultdict(int)
        for edge in edges:
            incoming[edge.target].append(edge.source)
            outgoing[edge.source].append(edge.target)
        for x, _, _, _ in positions.values():
            column_sizes[x] += 1

        node_ids = {node.source_id for node in nodes}
        for edge in edges:
            source, target = edge.source, edge.target
            if source not in node_ids or target not in node_ids:
                continue
            if cls._gateway_identity(source) or cls._gateway_identity(target):
                continue
            if len(outgoing[source]) != 1 or len(incoming[target]) != 1:
                continue
            sx, sy, _, sh = positions[source]
            tx, _, tw, th = positions[target]
            if column_sizes[sx] <= 1 or column_sizes[tx] != 1 or sh != th:
                continue
            positions[target] = (tx, sy, tw, th)

    @classmethod
    def _validate_source(
        cls,
        nodes: list[_Node],
        edges: list[_Edge],
        id_mapping: dict[str, str],
    ) -> list[DotConversionDiagnostic]:
        diagnostics: list[DotConversionDiagnostic] = []
        incoming: dict[str, list[_Edge]] = defaultdict(list)
        outgoing: dict[str, list[_Edge]] = defaultdict(list)
        edge_indexes = {id(edge): index for index, edge in enumerate(edges, 1)}
        for edge in edges:
            incoming[edge.target].append(edge)
            outgoing[edge.source].append(edge)

        gateways = [node for node in nodes if node.kind.endswith("Gateway")]
        node_by_id = {node.source_id: node for node in nodes}
        identified: dict[str, list[tuple[str, str, _Node]]] = defaultdict(list)
        for node in gateways:
            identity = cls._gateway_identity(node.source_id)
            if identity is None:
                diagnostics.append(
                    DotConversionDiagnostic(
                        code="unpaired_gateway",
                        severity="warning",
                        message="The gateway cannot be paired from source naming evidence.",
                        source_element_ids=[node.source_id],
                        derived_element_ids=[id_mapping[node.source_id]],
                    )
                )
                continue
            family, role, suffix = identity
            identified[suffix].append((family, role, node))
            degree = len(outgoing[node.source_id]) if role == "split" else len(incoming[node.source_id])
            if degree < 2:
                diagnostics.append(
                    DotConversionDiagnostic(
                        code="gateway_degree",
                        severity="warning",
                        message=f"The {role} gateway has fewer than two branches.",
                        source_element_ids=[node.source_id],
                        derived_element_ids=[id_mapping[node.source_id]],
                    )
                )
        for edge in edges:
            if not edge.condition:
                continue
            if node_by_id[edge.source].kind in {"exclusiveGateway", "inclusiveGateway"}:
                continue
            diagnostics.append(
                DotConversionDiagnostic(
                    code="unsupported_condition_context",
                    severity="warning",
                    message=(
                        "The source condition cannot be represented on a sequence flow "
                        "from this BPMN element type."
                    ),
                    source_element_ids=[edge.source, edge.source_key],
                    derived_element_ids=[
                        id_mapping[edge.source],
                        _stable_id(
                            "Flow",
                            f"{edge_indexes[id(edge)]}:{edge.source}->{edge.target}",
                        ),
                    ],
                )
            )

        for suffix, members in identified.items():
            splits = [member for member in members if member[1] == "split"]
            joins = [member for member in members if member[1] == "join"]
            if len(splits) > 1 or len(joins) > 1:
                ambiguous = [member[2] for member in (*splits, *joins)]
                diagnostics.append(
                    DotConversionDiagnostic(
                        code="ambiguous_gateway_pair",
                        severity="warning",
                        message="Gateway naming does not identify a unique split/join pair.",
                        source_element_ids=[node.source_id for node in ambiguous],
                        derived_element_ids=[
                            id_mapping[node.source_id] for node in ambiguous
                        ],
                    )
                )
                continue
            if not splits or not joins:
                for _, _, node in members:
                    diagnostics.append(
                        DotConversionDiagnostic(
                            code="unpaired_gateway",
                            severity="warning",
                            message="No corresponding split or join gateway was found.",
                            source_element_ids=[node.source_id],
                            derived_element_ids=[id_mapping[node.source_id]],
                        )
                    )
                continue
            split_family, _, split = splits[0]
            join_family, _, join = joins[0]
            if split_family != join_family or split.kind != join.kind:
                diagnostics.append(
                    DotConversionDiagnostic(
                        code="gateway_type_mismatch",
                        severity="error",
                        message="The named split and join gateway types are inconsistent.",
                        source_element_ids=[split.source_id, join.source_id],
                        derived_element_ids=[id_mapping[split.source_id], id_mapping[join.source_id]],
                    )
                )
            elif suffix not in cls._gateway_pairs(nodes, edges):
                diagnostics.append(
                    DotConversionDiagnostic(
                        code="unpaired_gateway",
                        severity="warning",
                        message="The named join is not reachable from its split gateway.",
                        source_element_ids=[split.source_id, join.source_id],
                        derived_element_ids=[id_mapping[split.source_id], id_mapping[join.source_id]],
                    )
                )
        return diagnostics

    @classmethod
    def _validate_serialized(
        cls,
        xml: str,
        nodes: list[_Node],
        edges: list[_Edge],
        id_mapping: dict[str, str],
        starts: list[_Node],
        *,
        source_nodes: list[_Node] | None = None,
        source_edges: list[_Edge] | None = None,
        source_to_node: dict[str, str] | None = None,
    ) -> list[DotConversionDiagnostic]:
        root = ET.fromstring(xml)
        process = root.find(f".//{{{BPMN}}}process")
        if process is None:
            return [
                DotConversionDiagnostic(
                    code="structural_preservation_failed",
                    severity="error",
                    message="The serialized BPMN process element is missing.",
                )
            ]
        semantic_tags = {f"{{{BPMN}}}{node.kind}" for node in nodes}
        derived_nodes = [element for element in process if element.tag in semantic_tags]
        flows = process.findall(f"{{{BPMN}}}sequenceFlow")
        expected_nodes = {id_mapping[node.source_id]: node for node in nodes}
        actual_nodes = {
            element.get("id"): element
            for element in derived_nodes
            if element.get("id") is not None
        }
        node_ids = set(actual_nodes)
        node_by_source = {node.source_id: node for node in nodes}
        expected_flows = {
            cls._flow_id(edge, index): edge
            for index, edge in enumerate(edges, 1)
        }
        actual_flows = {
            flow.get("id"): flow for flow in flows if flow.get("id") is not None
        }
        expected_incoming: dict[str, list[str]] = defaultdict(list)
        expected_outgoing: dict[str, list[str]] = defaultdict(list)
        for flow_id, edge in expected_flows.items():
            expected_outgoing[edge.source].append(flow_id)
            expected_incoming[edge.target].append(flow_id)

        structural_valid = (
            len(derived_nodes) == len(nodes)
            and len(actual_nodes) == len(nodes)
            and set(actual_nodes) == set(expected_nodes)
            and len(flows) == len(edges)
            and len(actual_flows) == len(edges)
            and set(actual_flows) == set(expected_flows)
        )
        semantic_valid = True

        if structural_valid:
            for derived_id, node in expected_nodes.items():
                element = actual_nodes[derived_id]
                incoming_refs = [
                    item.text or "" for item in element.findall(f"{{{BPMN}}}incoming")
                ]
                outgoing_refs = [
                    item.text or "" for item in element.findall(f"{{{BPMN}}}outgoing")
                ]
                if (
                    element.tag != f"{{{BPMN}}}{node.kind}"
                    or sorted(incoming_refs) != sorted(expected_incoming[node.source_id])
                    or sorted(outgoing_refs) != sorted(expected_outgoing[node.source_id])
                ):
                    structural_valid = False
                if (
                    element.get("name") != (node.label or None)
                    or element.get(f"{{{FLOWSEEK}}}sourceId")
                    != cls._tracked_source_id(node)
                    or element.get(f"{{{FLOWSEEK}}}sourceIds")
                    != cls._tracked_source_ids(node)
                ):
                    semantic_valid = False

            for flow_id, edge in expected_flows.items():
                flow = actual_flows[flow_id]
                if (
                    flow.get("sourceRef") != id_mapping[edge.source]
                    or flow.get("targetRef") != id_mapping[edge.target]
                ):
                    structural_valid = False
                if flow.get("name") != (edge.label or None):
                    semantic_valid = False
                if flow.get(f"{{{FLOWSEEK}}}sourceId") != (edge.source_id or None):
                    semantic_valid = False
                conditions = flow.findall(f"{{{BPMN}}}conditionExpression")
                expected_condition = (
                    edge.condition
                    if node_by_source[edge.source].kind
                    in {"exclusiveGateway", "inclusiveGateway"}
                    else ""
                )
                if expected_condition:
                    if (
                        len(conditions) != 1
                        or conditions[0].text != expected_condition
                        or conditions[0].get(f"{{{XSI}}}type")
                        != "bpmn:tFormalExpression"
                    ):
                        semantic_valid = False
                elif conditions:
                    semantic_valid = False

        source_reachable = cls._reachable(starts, edges)
        derived_edges = [
            _Edge(
                source=edge.source,
                target=edge.target,
            )
            for flow_id, edge in expected_flows.items()
            if flow_id in actual_flows
            and actual_flows[flow_id].get("sourceRef") == id_mapping[edge.source]
            and actual_flows[flow_id].get("targetRef") == id_mapping[edge.target]
        ]
        derived_reachable = cls._reachable(starts, derived_edges)
        if source_nodes is not None and source_edges is not None and source_to_node is not None:
            original_starts = [node for node in source_nodes if node.kind == "startEvent"]
            mapped_source_reachable = {
                source_to_node[node_id]
                for node_id in cls._reachable(original_starts, source_edges)
            }
            structural_valid = structural_valid and mapped_source_reachable == source_reachable
        structural_valid = (
            structural_valid
            and source_reachable == derived_reachable
            and len(derived_edges) == len(edges)
            and all(
                flow.get("sourceRef") in node_ids and flow.get("targetRef") in node_ids
                for flow in flows
            )
        )
        diagnostics: list[DotConversionDiagnostic] = []
        if not structural_valid:
            diagnostics.append(
                DotConversionDiagnostic(
                    code="structural_preservation_failed",
                    severity="error",
                    message=(
                        "The derived BPMN graph does not preserve source elements, "
                        "flow references, or reachability."
                    ),
                    source_element_ids=sorted(id_mapping),
                    derived_element_ids=sorted(id_mapping.values()),
                )
            )
        if not semantic_valid:
            diagnostics.append(
                DotConversionDiagnostic(
                    code="semantic_preservation_failed",
                    severity="error",
                    message=(
                        "The derived BPMN does not preserve source names, source IDs, "
                        "or supported conditions."
                    ),
                    source_element_ids=sorted(id_mapping),
                    derived_element_ids=sorted(id_mapping.values()),
                )
            )
        return diagnostics

    @staticmethod
    def _port_y(bounds: _Bounds, index: int, total: int) -> float:
        _, y, _, height = bounds
        if total <= 1:
            return y + height / 2
        available = max(height - 18.0, 12.0)
        step = min(14.0, available / (total - 1))
        return y + height / 2 + (index - (total - 1) / 2) * step

    @staticmethod
    def _deduplicate_points(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
        result: list[tuple[float, float]] = []
        for point in points:
            rounded = (round(point[0], 1), round(point[1], 1))
            if not result or rounded != result[-1]:
                result.append(rounded)
        index = 1
        while index < len(result) - 1:
            previous, current, following = result[index - 1 : index + 2]
            if ((previous[0] == current[0] == following[0]
                 and min(previous[1], following[1]) <= current[1] <= max(previous[1], following[1]))
                or (previous[1] == current[1] == following[1]
                    and min(previous[0], following[0]) <= current[0] <= max(previous[0], following[0]))):
                result.pop(index)
            else:
                index += 1
        return result

    @staticmethod
    def _segment_hits_bounds(
        start: tuple[float, float],
        end: tuple[float, float],
        bounds: _Bounds,
    ) -> bool:
        x1, y1 = start
        x2, y2 = end
        x, y, width, height = bounds
        if y1 == y2:
            return y < y1 < y + height and max(min(x1, x2), x) < min(
                max(x1, x2), x + width
            )
        if x1 == x2:
            return x < x1 < x + width and max(min(y1, y2), y) < min(
                max(y1, y2), y + height
            )
        return True

    @staticmethod
    def _segments_cross(
        first: tuple[tuple[float, float], tuple[float, float]],
        second: tuple[tuple[float, float], tuple[float, float]],
    ) -> bool:
        (_, ay1), (_, ay2) = first
        (_, by1), (_, by2) = second
        horizontal_a = ay1 == ay2
        horizontal_b = by1 == by2
        if horizontal_a == horizontal_b:
            return False
        horizontal = first if horizontal_a else second
        vertical = second if horizontal_a else first
        (hx1, hy), (hx2, _) = horizontal
        (vx, vy1), (_, vy2) = vertical
        return min(hx1, hx2) < vx < max(hx1, hx2) and min(vy1, vy2) < hy < max(vy1, vy2)

    @staticmethod
    def _segments_overlap(
        first: tuple[tuple[float, float], tuple[float, float]],
        second: tuple[tuple[float, float], tuple[float, float]],
    ) -> bool:
        (ax1, ay1), (ax2, ay2) = first
        (bx1, by1), (bx2, by2) = second
        if ay1 == ay2 == by1 == by2:
            return max(min(ax1, ax2), min(bx1, bx2)) < min(max(ax1, ax2), max(bx1, bx2))
        if ax1 == ax2 == bx1 == bx2:
            return max(min(ay1, ay2), min(by1, by2)) < min(max(ay1, ay2), max(by1, by2))
        return False

    @classmethod
    def _select_forward_route(
        cls,
        source: str,
        target: str,
        start: tuple[float, float],
        end: tuple[float, float],
        positions: dict[str, _Bounds],
        prior_routes: list[list[tuple[float, float]]],
        *,
        delay_bend_to_target: bool = False,
    ) -> list[tuple[float, float]]:
        start_x, start_y = start
        end_x, end_y = end
        if start_y == end_y:
            direct = [start, end]
            if not any(
                cls._segment_hits_bounds(start, end, bounds)
                for node_id, bounds in positions.items()
                if node_id not in {source, target}
            ):
                return direct

        minimum = start_x + 20.0
        maximum = end_x - 20.0
        midpoint = (start_x + end_x) / 2
        channels = {minimum, maximum, midpoint}
        if delay_bend_to_target:
            channels.update(
                end_x - clearance
                for clearance in (24.0, 32.0, 40.0, 48.0, 56.0, 64.0, 80.0)
                if minimum <= end_x - clearance <= maximum
            )
        for node_id, (x, _, width, _) in positions.items():
            if node_id in {source, target}:
                continue
            for channel in (x - 25.0, x + width + 25.0):
                if minimum <= channel <= maximum:
                    channels.add(channel)

        prior_segments = [
            (route[index], route[index + 1])
            for route in prior_routes
            for index in range(len(route) - 1)
        ]
        for prior_start, prior_end in prior_segments:
            for coordinate in (prior_start[0], prior_end[0]):
                for offset in (-2.0, 2.0):
                    channel = coordinate + offset
                    if minimum <= channel <= maximum:
                        channels.add(channel)

        def score(points: list[tuple[float, float]]) -> tuple[float, ...]:
            segments = list(pairwise(points))
            collisions = sum(
                cls._segment_hits_bounds(segment_start, segment_end, bounds)
                for segment_start, segment_end in segments
                for node_id, bounds in positions.items()
                if node_id not in {source, target}
            )
            crossings = sum(
                cls._segments_cross(segment, prior)
                for segment in segments
                for prior in prior_segments
            )
            overlaps = sum(
                cls._segments_overlap(segment, prior)
                for segment in segments
                for prior in prior_segments
            )
            final_start, final_end = segments[-1]
            final_clearance = int(
                final_start[1] != final_end[1]
                or abs(final_start[0] - final_end[0]) < 24.0
                or any(cls._segments_overlap(segments[-1], prior) for prior in prior_segments)
            )
            length = sum(
                abs(segment_start[0] - segment_end[0])
                + abs(segment_start[1] - segment_end[1])
                for segment_start, segment_end in segments
            )
            target_bend_distance = abs(end_x - points[-2][0])
            source_horizontal = abs(points[1][0] - start_x) if len(points) > 2 else end_x - start_x
            if delay_bend_to_target:
                return (
                    collisions,
                    crossings,
                    overlaps,
                    final_clearance,
                    target_bend_distance,
                    -source_horizontal,
                    len(points) - 2,
                    length,
                )
            return collisions, final_clearance, overlaps, crossings, len(points) - 2, length

        candidates = [
            cls._deduplicate_points(
                [start, (channel, start_y), (channel, end_y), end]
            )
            for channel in sorted(channels)
        ]
        top = min(y for _, y, _, _ in positions.values()) - 35.0
        bottom = max(y + height for _, y, _, height in positions.values()) + 35.0
        for clearance in (24.0, 40.0, 56.0, 80.0, 96.0):
            start_channel = start_x + clearance
            end_channel = end_x - clearance
            if start_channel <= end_channel:
                candidates.extend(
                    cls._deduplicate_points(
                        [
                            start,
                            (start_channel, start_y),
                            (start_channel, lane_y),
                            (end_channel, lane_y),
                            (end_channel, end_y),
                            end,
                        ]
                    )
                    for lane_y in (top, bottom)
                )
        return min(candidates, key=lambda points: (score(points), points))

    @staticmethod
    def _gateway_port(bounds: _Bounds, neighbor: _Bounds, outgoing: bool, forward: bool) -> _Port:
        x, y, width, height = bounds
        center_x, center_y = x + width / 2, y + height / 2
        neighbor_y = neighbor[1] + neighbor[3] / 2
        if forward and abs(neighbor_y - center_y) > height / 2:
            direction = -1 if neighbor_y < center_y else 1
            return _Port((center_x, center_y + direction * height / 2), (0, direction))
        return _Port((x + width if outgoing else x, center_y), (1 if outgoing else -1, 0))

    @classmethod
    def _select_port_route(
        cls, source: str, target: str, start: _Port, end: _Port,
        positions: dict[str, _Bounds], prior_routes: list[list[tuple[float, float]]],
    ) -> list[tuple[float, float]]:
        """Route between assigned vertices; preserve outward stubs before choosing bends."""
        a, b = start.stub(), end.stub()
        candidates = [
            [start.point, a, (a[0], b[1]), b, end.point],
            [start.point, a, (b[0], a[1]), b, end.point],
        ]
        xs = {a[0], b[0], (a[0] + b[0]) / 2}
        ys = {a[1], b[1], (a[1] + b[1]) / 2}
        for x, y, width, height in positions.values():
            # Obstacle clearance is distinct from the 24px gateway stub.
            # Nearby corridors avoid sending a bypass around the whole graph.
            for clearance in (12.0, 24.0):
                xs.update((x - clearance, x + width + clearance))
                ys.update((y - clearance, y + height + clearance))
        for x in sorted(xs):
            candidates.append([start.point, a, (x, a[1]), (x, b[1]), b, end.point])
        for y in sorted(ys):
            candidates.append([start.point, a, (a[0], y), (b[0], y), b, end.point])

        def valid(points: list[tuple[float, float]]) -> bool:
            for port, neighbor in ((start, points[1]), (end, points[-2])):
                dx, dy = neighbor[0] - port.point[0], neighbor[1] - port.point[1]
                if dx * port.direction[1] != dy * port.direction[0]:
                    return False
                if dx * port.direction[0] + dy * port.direction[1] < 24.0:
                    return False
            return not any(
                (b[0] - a[0]) * (c[0] - b[0]) + (b[1] - a[1]) * (c[1] - b[1]) < 0
                for a, b, c in zip(points, points[1:], points[2:])
            )

        routes = [cls._deduplicate_points(points) for points in candidates]
        routes = [points for points in routes if valid(points)]
        if not routes:
            raise ValueError(f'No direction-compatible route from {source} to {target}')
        return min(routes, key=lambda points: cls._route_score(points, positions, prior_routes))

    @classmethod
    def _route_score(cls, points, positions, prior_routes):
        segments = list(pairwise(points))
        collisions = sum(cls._segment_hits_bounds(a, b, bounds)
                         for a, b in segments for bounds in positions.values())
        overlap = 0.0
        contacts = set()
        crossings = 0
        def interior(point, segment):
            (x, y), (xx, yy) = segment
            return ((y == yy == point[1] and min(x, xx) < point[0] < max(x, xx))
                    or (x == xx == point[0] and min(y, yy) < point[1] < max(y, yy)))
        for index, prior in enumerate(prior_routes):
            old_segments = list(pairwise(prior))
            shared_start = points[0] == prior[0]
            shared_end = points[-1] == prior[-1]
            for a, b in segments:
                for c, d in old_segments:
                    if cls._segments_overlap((a, b), (c, d)):
                        axis = 0 if a[1] == b[1] else 1
                        amount = min(max(a[axis], b[axis]), max(c[axis], d[axis])) - max(min(a[axis], b[axis]), min(c[axis], d[axis]))
                        # Only a bounded stub of flows leaving the same port (or
                        # entering the same port) may coincide, never in/out flows.
                        same_stub = ((shared_start and (a, b) == segments[0] and (c, d) == old_segments[0])
                                     or (shared_end and (a, b) == segments[-1] and (c, d) == old_segments[-1]))
                        overlap += max(0.0, amount - 24.0) if same_stub else amount
                    crossings += int(cls._segments_cross((a, b), (c, d)))
            for point in points:
                near_shared = ((shared_start and abs(point[0]-points[0][0])+abs(point[1]-points[0][1]) <= 24)
                               or (shared_end and abs(point[0]-points[-1][0])+abs(point[1]-points[-1][1]) <= 24))
                if not near_shared and any(interior(point, old) for old in old_segments):
                    contacts.add((index, point))
            for point in prior:
                near_shared = ((shared_start and abs(point[0]-points[0][0])+abs(point[1]-points[0][1]) <= 24)
                               or (shared_end and abs(point[0]-points[-1][0])+abs(point[1]-points[-1][1]) <= 24))
                if not near_shared and any(interior(point, segment) for segment in segments):
                    contacts.add((index, point))
        length = sum(abs(a[0]-b[0]) + abs(a[1]-b[1]) for a, b in segments)
        bends = len(points)-2
        # Separate flow identity before optimizing geometry. A crossing must not
        # be traded for a distant detour merely to save one bend or crossing.
        return collisions, overlap, len(contacts), crossings*64 + bends*24 + length, crossings, bends, length, points

    @classmethod
    def _joint_route(cls, source, target, start, end, positions, prior_routes,
                     source_gateway=False, target_gateway=False):
        def choices(bounds, fallback, gateway, outgoing):
            if not gateway:
                return [fallback]
            x, y, w, h = bounds
            right = _Port((x+w, y+h/2), (1, 0))
            left = _Port((x, y+h/2), (-1, 0))
            return [right if outgoing else left,
                    _Port((x+w/2, y), (0, -1)), _Port((x+w/2, y+h), (0, 1))]
        routes = []
        for a in choices(positions[source], start, source_gateway, True):
            for b in choices(positions[target], end, target_gateway, False):
                try:
                    routes.append(cls._select_port_route(source, target, a, b, positions, prior_routes))
                except ValueError:
                    continue
        if not routes:
            raise ValueError(f'No orthogonal route from {source} to {target}')
        return min(routes, key=lambda points: cls._route_score(points, positions, prior_routes))

    def _build_xml(
        self,
        filename: str,
        nodes: list[_Node],
        edges: list[_Edge],
        id_mapping: dict[str, str],
        checksum: str,
        positions_override: dict[str, _Bounds] | None = None,
    ) -> str:
        definitions = ET.Element(
            f"{{{BPMN}}}definitions",
            {"id": "Definitions_FlowSeek", "targetNamespace": "https://flowseek.local/bpmn"},
        )
        process_id = _stable_id("Process", filename)
        process = ET.SubElement(
            definitions,
            f"{{{BPMN}}}process",
            {
                "id": process_id,
                "name": Path(filename).stem.replace("_", " "),
                "isExecutable": "false",
                f"{{{FLOWSEEK}}}sourceChecksum": checksum,
            },
        )
        incoming: dict[str, list[str]] = defaultdict(list)
        outgoing: dict[str, list[str]] = defaultdict(list)
        flow_ids: list[str] = []
        node_by_id = {node.source_id: node for node in nodes}
        for index, edge in enumerate(edges, 1):
            flow_id = self._flow_id(edge, index)
            flow_ids.append(flow_id)
            outgoing[edge.source].append(flow_id)
            incoming[edge.target].append(flow_id)
        for node in nodes:
            attrs = {
                "id": id_mapping[node.source_id],
                f"{{{FLOWSEEK}}}sourceId": self._tracked_source_id(node),
            }
            source_ids = self._tracked_source_ids(node)
            if source_ids is not None:
                attrs[f"{{{FLOWSEEK}}}sourceIds"] = source_ids
            if node.label:
                attrs["name"] = node.label
            element = ET.SubElement(process, f"{{{BPMN}}}{node.kind}", attrs)
            for flow_id in incoming[node.source_id]:
                ET.SubElement(element, f"{{{BPMN}}}incoming").text = flow_id
            for flow_id in outgoing[node.source_id]:
                ET.SubElement(element, f"{{{BPMN}}}outgoing").text = flow_id
        for flow_id, edge in zip(flow_ids, edges):
            attrs = {
                "id": flow_id,
                "sourceRef": id_mapping[edge.source],
                "targetRef": id_mapping[edge.target],
            }
            if edge.source_id:
                attrs[f"{{{FLOWSEEK}}}sourceId"] = edge.source_id
            if edge.label:
                attrs["name"] = edge.label
            sequence_flow = ET.SubElement(process, f"{{{BPMN}}}sequenceFlow", attrs)
            if edge.condition and node_by_id[edge.source].kind in {
                "exclusiveGateway",
                "inclusiveGateway",
            }:
                ET.SubElement(
                    sequence_flow,
                    f"{{{BPMN}}}conditionExpression",
                    {f"{{{XSI}}}type": "bpmn:tFormalExpression"},
                ).text = edge.condition

        plane = ET.SubElement(
            ET.SubElement(definitions, f"{{{BPMNDI}}}BPMNDiagram", {"id": "Diagram_FlowSeek"}),
            f"{{{BPMNDI}}}BPMNPlane",
            {"id": "Plane_FlowSeek", "bpmnElement": process_id},
        )
        ranks = self._ranks(nodes, edges)
        by_rank = self._ordered_layers(nodes, edges, ranks)
        metadata = self._layout_metadata(nodes, edges)
        max_rows = max(len(layer) for layer in by_rank.values())
        row_gap = 130.0
        center_y = 130.0 + (max_rows - 1) * row_gap / 2
        layer_widths = {
            rank: max(self._node_size(node)[0] for node in layer)
            for rank, layer in by_rank.items()
        }
        rank_x: dict[int, float] = {}
        cursor_x = 100.0
        previous_rank: int | None = None
        for rank in sorted(by_rank):
            if previous_rank is not None:
                previous_gateway_only = all(
                    node.kind.endswith("Gateway") for node in by_rank[previous_rank]
                )
                current_gateway_only = all(
                    node.kind.endswith("Gateway") for node in by_rank[rank]
                )
                gap = 55.0 if previous_gateway_only and current_gateway_only else 80.0
                cursor_x += layer_widths[previous_rank] + gap
            rank_x[rank] = cursor_x
            previous_rank = rank

        positions: dict[str, _Bounds] = {}
        layout_nodes: list[_Node] = []
        for rank in sorted(by_rank):
            layer = by_rank[rank]
            for row, node in enumerate(layer):
                width, height = self._node_size(node)
                x = rank_x[rank]
                if node.source_id in metadata.paired_gateway_ids and len(layer) == 1:
                    y = center_y - height / 2
                else:
                    y = center_y + (row - (len(layer) - 1) / 2) * row_gap - height / 2
                positions[node.source_id] = (x, y, width, height)
                layout_nodes.append(node)
        self._align_linear_branch_continuations(nodes, edges, positions)
        self._align_gateway_axes(positions, edges, metadata, center_y, row_gap)
        if positions_override is not None:
            positions = dict(positions_override)
        for node in layout_nodes:
            x, y, width, height = positions[node.source_id]
            shape = ET.SubElement(
                plane,
                f"{{{BPMNDI}}}BPMNShape",
                {
                    "id": f"{id_mapping[node.source_id]}_di",
                    "bpmnElement": id_mapping[node.source_id],
                },
            )
            ET.SubElement(
                shape,
                f"{{{DC}}}Bounds",
                {"x": str(x), "y": str(y), "width": str(width), "height": str(height)},
            )
        outgoing_edges: dict[str, list[int]] = defaultdict(list)
        incoming_edges: dict[str, list[int]] = defaultdict(list)
        for edge_index, edge in enumerate(edges):
            outgoing_edges[edge.source].append(edge_index)
            incoming_edges[edge.target].append(edge_index)
        for source, edge_indexes in outgoing_edges.items():
            edge_indexes.sort(
                key=lambda index: (
                    positions[edges[index].target][1] + positions[edges[index].target][3] / 2,
                    edges[index].target,
                    index,
                )
            )
        for target, edge_indexes in incoming_edges.items():
            edge_indexes.sort(
                key=lambda index: (
                    positions[edges[index].source][1] + positions[edges[index].source][3] / 2,
                    edges[index].source,
                    index,
                )
            )
        outgoing_port = {
            edge_index: self._port_y(positions[source], order, len(edge_indexes))
            for source, edge_indexes in outgoing_edges.items()
            for order, edge_index in enumerate(edge_indexes)
        }
        incoming_port = {
            edge_index: self._port_y(positions[target], order, len(edge_indexes))
            for target, edge_indexes in incoming_edges.items()
            for order, edge_index in enumerate(edge_indexes)
        }
        source_ports: dict[int, _Port] = {}
        target_ports: dict[int, _Port] = {}
        for edge_index, edge in enumerate(edges):
            source_bounds, target_bounds = positions[edge.source], positions[edge.target]
            forward = ranks[edge.target] > ranks[edge.source]
            source_ports[edge_index] = (
                self._gateway_port(source_bounds, target_bounds, True, forward)
                if node_by_id[edge.source].kind.endswith('Gateway')
                else _Port((source_bounds[0] + source_bounds[2], outgoing_port[edge_index]), (1, 0))
            )
            target_ports[edge_index] = (
                self._gateway_port(target_bounds, source_bounds, False, forward)
                if node_by_id[edge.target].kind.endswith('Gateway')
                else _Port((target_bounds[0], incoming_port[edge_index]), (-1, 0))
            )
            for ports, node_id, bounds, outgoing_side in (
                (source_ports, edge.source, source_bounds, True),
                (target_ports, edge.target, target_bounds, False),
            ):
                port = ports[edge_index]
                if port.direction[0] == 0 and any(
                    self._segment_hits_bounds(port.point, port.stub(), other)
                    for other_id, other in positions.items() if other_id != node_id
                ):
                    ports[edge_index] = self._gateway_port(bounds, bounds, outgoing_side, False)
        bottom = max(y + height for _, y, _, height in positions.values())
        back_edges = [
            index
            for index, edge in enumerate(edges)
            if ranks[edge.target] <= ranks[edge.source]
        ]
        back_lane = {edge_index: bottom + 80.0 + lane * 34.0 for lane, edge_index in enumerate(back_edges)}

        def route_priority(edge_index: int) -> tuple[int, int]:
            edge = edges[edge_index]
            source_identity = self._gateway_identity(edge.source)
            target_identity = self._gateway_identity(edge.target)
            if edge_index in metadata.gateway_chain_edges:
                return 0, edge_index
            if (source_identity and source_identity[1] == "split") or (
                target_identity and target_identity[1] == "join"
            ):
                return 1, edge_index
            if ranks[edge.target] <= ranks[edge.source]:
                return 4, edge_index
            return 2, edge_index

        routes_by_index: dict[int, list[tuple[float, float]]] = {}
        routed: list[list[tuple[float, float]]] = []
        for edge_index in sorted(range(len(edges)), key=route_priority):
            edge = edges[edge_index]
            source, target = edge.source, edge.target
            sx, sy, sw, sh = positions[source]
            tx, ty, _, th = positions[target]
            if edge_index in metadata.gateway_chain_edges:
                axis_y = sy + sh / 2
                target_axis_y = ty + th / 2
                if axis_y != target_axis_y:
                    raise ValueError("Gateway-chain nodes must share a horizontal axis")
                points = [(sx + sw, axis_y), (tx, target_axis_y)]
            elif ranks[target] > ranks[source]:
                points = self._joint_route(
                    source, target, source_ports[edge_index], target_ports[edge_index], positions, routed,
                    node_by_id[source].kind.endswith('Gateway'), node_by_id[target].kind.endswith('Gateway'),
                )
            else:
                lane_y = back_lane[edge_index]
                start = source_ports[edge_index].point
                end = target_ports[edge_index].point
                points = [
                    start,
                    (start[0] + 35.0, start[1]),
                    (sx + sw + 35.0, lane_y),
                    (tx - 35.0, lane_y),
                    (end[0] - 35.0, end[1]),
                    end,
                ]
            points = self._deduplicate_points(points)
            routes_by_index[edge_index] = points
            routed.append(points)

        for edge_index, (flow_id, _) in enumerate(zip(flow_ids, edges)):
            edge_di = ET.SubElement(
                plane, f"{{{BPMNDI}}}BPMNEdge", {"id": f"{flow_id}_di", "bpmnElement": flow_id}
            )
            points = routes_by_index[edge_index]
            for x, y in points:
                ET.SubElement(edge_di, f"{{{DI}}}waypoint", {"x": str(x), "y": str(y)})
        return ET.tostring(definitions, encoding="utf-8", xml_declaration=True).decode("utf-8")

    def _semantic_failure(
        self,
        filename: str,
        source: ProcessRepresentation,
        checksum: str,
        diagnostics: list[DotConversionDiagnostic],
    ) -> DotToBpmnResponse:
        errors = [item for item in diagnostics if item.severity == "error"]
        issues = [
            DotConversionIssue(
                code=item.code,
                message=item.message,
                node_id=item.source_element_ids[0] if item.source_element_ids else None,
            )
            for item in errors
        ]
        warnings = [
            DotConversionIssue(
                code=item.code,
                message=item.message,
                node_id=item.source_element_ids[0] if item.source_element_ids else None,
            )
            for item in diagnostics
            if item.severity == "warning"
        ]
        return DotToBpmnResponse(
            filename=filename,
            source_representation=source,
            conversion=DotToBpmnReport(
                status="failed",
                adapter=self.adapter_name,
                semantic_validation_status="failed",
                source_checksum=checksum,
                warnings=warnings,
                issues=issues,
                diagnostics=diagnostics,
            ),
        )

    @staticmethod
    def _failed(
        filename: str,
        source: ProcessRepresentation,
        checksum: str,
        code: str,
        message: str,
        node_id: str | None = None,
    ) -> DotToBpmnResponse:
        return DotToBpmnResponse(
            filename=filename,
            source_representation=source,
            conversion=DotToBpmnReport(
                status="failed",
                adapter="dot_to_bpmn_v2",
                semantic_validation_status="failed",
                source_checksum=checksum,
                issues=[DotConversionIssue(code=code, message=message, node_id=node_id)],
                diagnostics=[
                    DotConversionDiagnostic(
                        code=code,
                        severity="error",
                        message=message,
                        source_element_ids=[node_id] if node_id else [],
                    )
                ],
            ),
        )
