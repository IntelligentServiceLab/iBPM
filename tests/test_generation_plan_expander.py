"""Isolated expansion checks using the existing authoritative converter."""
import copy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.services.process_graph_to_bpmn import convert_process_graph_to_bpmn
from evaluation.generation.plan_expander import ExpansionError, expand_plan

CASES = json.loads(Path("evaluation/generation/plan-draft/positive.json").read_text(encoding="utf-8"))["cases"]
BY_ID = {case["id"]: case for case in CASES}
NEGATIVE = json.loads(Path("evaluation/generation/plan-draft/negative.json").read_text(encoding="utf-8"))


def mutated(case):
    value = copy.deepcopy(BY_ID[case["base"]]["plan"])
    for patch in case["patch"]:
        parts = [p.replace("~1", "/").replace("~0", "~") for p in patch["path"].split("/")[1:]]
        parent = value
        for key in parts[:-1]:
            parent = parent[int(key)] if isinstance(parent, list) else parent[key]
        key = parts[-1]
        if isinstance(parent, list):
            if key == "-":
                parent.append(copy.deepcopy(patch["value"]))
            elif patch["op"] == "remove":
                parent.pop(int(key))
            elif patch["op"] == "replace":
                parent[int(key)] = copy.deepcopy(patch["value"])
            else:
                parent.insert(int(key), copy.deepcopy(patch["value"]))
        elif patch["op"] == "remove":
            del parent[key]
        else:
            parent[key] = copy.deepcopy(patch["value"])
    return value


@pytest.mark.parametrize("case", NEGATIVE["cases"], ids=lambda c: c["id"])
def test_negative_cases_at_their_responsibility_boundary(case):
    payload = mutated(case)
    if case["stage"] == "schema":
        with pytest.raises(ValidationError):
            expand_plan(payload)
    elif case["stage"] == "expansion_precondition":
        with pytest.raises(ExpansionError) as error:
            expand_plan(payload)
        assert error.value.code == case["code"]
        assert error.value.path.startswith("/flow/")
    else:
        # Semantic distortions remain technically legal. No language understanding
        # is claimed by either the expander or the existing graph validator.
        graph = expand_plan(payload)
        assert "BPMNDiagram" in convert_process_graph_to_bpmn(graph)
        original = expand_plan(BY_ID[case["base"]]["plan"])
        if case["id"] == "parallel-made-serial":
            assert any(b.kind == "and" for b in original.blocks)
            assert not any(b.kind == "and" for b in graph.blocks)
        elif case["id"] == "invent-limit":
            assert "最多三次" in [e.condition for e in graph.edges]
            assert "最多三次" not in [e.condition for e in original.edges]
        else:
            assert any("待完善" in (n.label or "") for n in graph.nodes)
            assert not any("待完善" in (n.label or "") for n in original.nodes)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_expanded_references_and_control_flow(case):
    graph = expand_plan(case["plan"])
    nodes = {n.id: n for n in graph.nodes}
    ids = [*nodes, *(e.id for e in graph.edges), *(b.id for b in graph.blocks), *(l.id for l in graph.lanes)]
    assert len(ids) == len(set(ids))
    for edge in graph.edges:
        assert edge.source in nodes and edge.target in nodes
        assert nodes[edge.source].scope_id == nodes[edge.target].scope_id
        assert not edge.is_default or edge.condition is None
    for block in graph.blocks:
        assert block.entry_id != block.exit_id
        assert {block.entry_id, block.exit_id} <= set(block.member_node_ids)
        assert all(nodes[n].scope_id == block.scope_id for n in block.member_node_ids)
        if block.kind == "loop":
            back = next(e for e in graph.edges if e.id == block.return_edge_id)
            exit_edge = next(e for e in graph.edges if e.id == block.exit_edge_id)
            assert (back.source, back.target) == (block.exit_id, block.entry_id)
            assert exit_edge.source == block.exit_id and exit_edge.target not in block.member_node_ids
            assert back.condition and exit_edge.condition and not back.is_default and not exit_edge.is_default
        if block.kind == "or":
            assert sum(e.is_default for e in graph.edges if e.source == block.entry_id) == 1
    if graph.lanes:
        lanes = {lane.id for lane in graph.lanes}
        assert all(n.lane_id in lanes if n.scope_id is None else n.lane_id is None for n in graph.nodes)
    if case["id"] in {"xor-and", "and-xor", "loop-xor"}:
        assert len(graph.blocks) == 2
        a, b = [set(block.member_node_ids) for block in graph.blocks]
        assert a < b or b < a
    if case["id"] in {"abstract-activity", "abstract-repeat"}:
        assert not graph.blocks and not any("待完善" in (n.label or "") for n in graph.nodes)
    if case["id"] == "abstract-condition-skip":
        block = graph.blocks[0]
        assert any(e.source == block.entry_id and e.target == block.exit_id and e.is_default for e in graph.edges)
        assert [n.label for n in graph.nodes if n.kind == "activity"] == ["进行相应处理"]


def test_unsupported_result_never_produces_partial_graph():
    case = NEGATIVE["request_cases"][0]
    with pytest.raises(ExpansionError, match="unsupported_plan"):
        expand_plan(case["expected"])


def test_unknown_exit_can_be_explicitly_represented_not_invented():
    # This is a supplied Plan, not a claim to infer it automatically from text.
    plan = copy.deepcopy(BY_ID["unresolved-local"]["plan"])
    step = plan["flow"]["steps"][1]
    step.update(name="循环控制待确认", known_content="用户要求循环但停止语义未确定", question="何时退出循环？")
    graph = expand_plan(plan)
    assert not graph.blocks
    assert not any(e.condition for e in graph.edges)
    assert any("何时退出" in str(n.attributes) for n in graph.nodes)


@pytest.mark.parametrize("corruption", ["duplicate", "dangling"])
def test_existing_authority_rejects_corrupted_expansion(corruption):
    from app.services.process_graph_to_bpmn import ProcessGraphToBpmnError

    graph = expand_plan(BY_ID["sequence"]["plan"])
    if corruption == "duplicate":
        graph.nodes[1].id = graph.nodes[0].id
    else:
        graph.edges[0].target = "missing"
    with pytest.raises(ProcessGraphToBpmnError):
        convert_process_graph_to_bpmn(graph)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_expand_and_existing_converter(case):
    graph = expand_plan(case["plan"])
    assert graph.model_dump() == expand_plan(case["plan"]).model_dump()
    assert len({n.id for n in graph.nodes}) == len(graph.nodes)
    assert "BPMNDiagram" in convert_process_graph_to_bpmn(graph)
    if case["id"] == "unresolved-local":
        node = next(n for n in graph.nodes if "待完善" in (n.label or ""))
        assert node.attributes["generation_plan_documentation"]
        # BPMN documentation serialization is deliberately not claimed here.
    if case["id"] == "same-label":
        assert len([n for n in graph.nodes if n.label == "审核材料"]) == 2
