"""Notation-neutral ProcessGraph validation and compatibility helpers."""

from __future__ import annotations

from app.schemas import (
    ProcessDraft,
    ProcessGraph,
    ProcessGraphValidationIssue,
    ProcessGraphValidationResult,
    ProcessNotation,
    ProcessRepresentation,
    TargetNotation,
)


def validate_process_graph(
    graph: ProcessGraph,
) -> tuple[
    ProcessGraphValidationResult,
    ProcessGraphValidationResult,
]:
    """Return common and notation-specific validation results."""

    common_issues: list[ProcessGraphValidationIssue] = []
    notation_issues: list[ProcessGraphValidationIssue] = []
    node_ids = [node.id for node in graph.nodes]
    edge_ids = [edge.id for edge in graph.edges]
    group_ids = [group.id for group in graph.groups]
    known_nodes = set(node_ids)

    if graph.schema_version == "1.1":
        required_graph = {"schema_version", "notation", "nodes", "edges", "blocks", "lanes"}
        required_node = {"id", "kind", "label", "scope_id", "lane_id"}
        required_edge = {"id", "source", "target", "kind", "label", "condition", "is_default"}
        required_block = {"id", "kind", "scope_id", "entry_id", "exit_id", "member_node_ids"}
        for field in sorted(required_graph - graph.model_fields_set):
            common_issues.append(ProcessGraphValidationIssue(code="missing_model_field", message=f"ProcessGraph 1.1 requires {field}", path=field))
        for index, node in enumerate(graph.nodes):
            for field in sorted(required_node - node.model_fields_set):
                common_issues.append(ProcessGraphValidationIssue(code="missing_model_field", message=f"Node {node.id} requires {field}", path=f"nodes.{index}.{field}"))
        for index, edge in enumerate(graph.edges):
            for field in sorted(required_edge - edge.model_fields_set):
                common_issues.append(ProcessGraphValidationIssue(code="missing_model_field", message=f"Edge {edge.id} requires {field}", path=f"edges.{index}.{field}"))
        for index, block in enumerate(graph.blocks):
            for field in sorted(required_block - block.model_fields_set):
                common_issues.append(ProcessGraphValidationIssue(code="missing_model_field", message=f"Block {block.id} requires {field}", path=f"blocks.{index}.{field}"))
            if block.kind == "loop":
                for field in sorted({"return_edge_id", "exit_edge_id"} - block.model_fields_set):
                    common_issues.append(ProcessGraphValidationIssue(code="missing_model_field", message=f"Loop {block.id} requires {field}", path=f"blocks.{index}.{field}"))
        if graph.groups:
            common_issues.append(ProcessGraphValidationIssue(code="unsupported_groups", message="ProcessGraph 1.1 groups must be empty", path="groups"))
        if graph.notation != "bpmn":
            notation_issues.append(ProcessGraphValidationIssue(code="unsupported_notation", message="ProcessGraph 1.1 requires bpmn notation", path="notation"))

    _append_duplicate_issues(common_issues, node_ids, "duplicate_node_id", "nodes")
    _append_duplicate_issues(common_issues, edge_ids, "duplicate_edge_id", "edges")
    _append_duplicate_issues(common_issues, group_ids, "duplicate_group_id", "groups")

    for index, edge in enumerate(graph.edges):
        if edge.source not in known_nodes:
            common_issues.append(
                ProcessGraphValidationIssue(
                    code="missing_edge_source",
                    message=f"Edge {edge.id} references missing source node {edge.source}",
                    path=f"edges.{index}.source",
                )
            )
        if edge.target not in known_nodes:
            common_issues.append(
                ProcessGraphValidationIssue(
                    code="missing_edge_target",
                    message=f"Edge {edge.id} references missing target node {edge.target}",
                    path=f"edges.{index}.target",
                )
            )
    for group_index, group in enumerate(graph.groups):
        for node_index, node_id in enumerate(group.node_ids):
            if node_id not in known_nodes:
                common_issues.append(
                    ProcessGraphValidationIssue(
                        code="missing_group_node",
                        message=f"Group {group.id} references missing node {node_id}",
                        path=f"groups.{group_index}.node_ids.{node_index}",
                    )
                )

    if graph.notation == "workflow_graph" and graph.nodes:
        incoming = {node_id: 0 for node_id in known_nodes}
        outgoing = {node_id: 0 for node_id in known_nodes}
        for edge in graph.edges:
            if edge.source in outgoing:
                outgoing[edge.source] += 1
            if edge.target in incoming:
                incoming[edge.target] += 1
        if not any(value == 0 for value in incoming.values()):
            notation_issues.append(
                ProcessGraphValidationIssue(
                    code="workflow_missing_entry",
                    message="Workflow graph requires at least one entry node",
                )
            )
        if not any(value == 0 for value in outgoing.values()):
            notation_issues.append(
                ProcessGraphValidationIssue(
                    code="workflow_missing_exit",
                    message="Workflow graph requires at least one exit node",
                )
            )
    elif graph.notation == "petri_net":
        kinds = {node.id: node.kind for node in graph.nodes}
        for index, edge in enumerate(graph.edges):
            source_kind = kinds.get(edge.source)
            target_kind = kinds.get(edge.target)
            if (
                source_kind
                and target_kind
                and {source_kind, target_kind} != {"place", "transition"}
            ):
                notation_issues.append(
                    ProcessGraphValidationIssue(
                        code="petri_non_bipartite_arc",
                        message="Petri-net arcs must connect a place and a transition",
                        path=f"edges.{index}",
                    )
                )

    return _result(common_issues), _result(notation_issues)


def resolve_target_notation(
    target: TargetNotation,
    draft: ProcessRepresentation | ProcessDraft | None,
) -> ProcessNotation:
    """Resolve `auto` without guessing notation from a filename or serialization alone."""

    if target != "auto":
        return target
    if isinstance(draft, ProcessDraft):
        return draft.notation
    if isinstance(draft, ProcessRepresentation) and draft.format == "bpmn_xml":
        return "bpmn"
    return "workflow_graph"


def _append_duplicate_issues(
    issues: list[ProcessGraphValidationIssue],
    values: list[str],
    code: str,
    path: str,
) -> None:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for value in values:
        if value in seen:
            duplicates.add(value)
        seen.add(value)
    for value in sorted(duplicates):
        issues.append(
            ProcessGraphValidationIssue(
                code=code,
                message=f"Duplicate identifier: {value}",
                path=path,
            )
        )


def _result(issues: list[ProcessGraphValidationIssue]) -> ProcessGraphValidationResult:
    return ProcessGraphValidationResult(status="failed" if issues else "passed", issues=issues)
