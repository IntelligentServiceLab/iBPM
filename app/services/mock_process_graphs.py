"""Small deterministic generation fixtures, separate from the process library."""

from app.schemas import ProcessGraph, ProcessGraphEdge, ProcessGraphNode


def mock_process_graph(scenario: str) -> ProcessGraph:
    """Return a fresh, self-contained ProcessGraph for one configured mock scenario."""
    if scenario not in {"sequential", "xor"}:
        raise ValueError(f"Unknown ProcessGraph mock scenario: {scenario}")

    nodes = [
        ProcessGraphNode(id="start", kind="start_event", label="开始"),
        ProcessGraphNode(id="review", kind="activity", label="审核申请"),
    ]
    edges = [ProcessGraphEdge(id="flow_1", source="start", target="review")]
    if scenario == "sequential":
        nodes.extend(
            [
                ProcessGraphNode(id="record", kind="activity", label="记录结果"),
                ProcessGraphNode(id="end", kind="end_event", label="结束"),
            ]
        )
        edges.extend(
            [
                ProcessGraphEdge(id="flow_2", source="review", target="record"),
                ProcessGraphEdge(id="flow_3", source="record", target="end"),
            ]
        )
    else:
        nodes.extend(
            [
                ProcessGraphNode(id="split", kind="xor_gateway"),
                ProcessGraphNode(id="approve", kind="activity", label="通过"),
                ProcessGraphNode(id="return", kind="activity", label="退回"),
                ProcessGraphNode(id="merge", kind="xor_gateway"),
                ProcessGraphNode(id="end", kind="end_event", label="结束"),
            ]
        )
        edges.extend(
            [
                ProcessGraphEdge(id="flow_2", source="review", target="split"),
                ProcessGraphEdge(id="flow_approve", source="split", target="approve", label="通过"),
                ProcessGraphEdge(id="flow_return", source="split", target="return", label="退回"),
                ProcessGraphEdge(id="flow_3", source="approve", target="merge"),
                ProcessGraphEdge(id="flow_4", source="return", target="merge"),
                ProcessGraphEdge(id="flow_5", source="merge", target="end"),
            ]
        )
    return ProcessGraph(notation="bpmn", nodes=nodes, edges=edges)
