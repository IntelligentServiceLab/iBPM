"""Isolated draft expander. No Provider, network, layout or final graph validator."""
from __future__ import annotations

from app.schemas import (
    ProcessGraph,
    ProcessGraphBlock,
    ProcessGraphEdge,
    ProcessGraphLane,
    ProcessGraphNode,
)
from evaluation.generation.plan_types import DRAFT_ADAPTER, Plan


class ExpansionError(ValueError):
    def __init__(self, code: str, path: str):
        self.code, self.path = code, path
        super().__init__(f"{code} at {path}")


def expand_plan(payload: dict) -> ProcessGraph:
    plan = DRAFT_ADAPTER.validate_python(payload)
    if not isinstance(plan, Plan):
        raise ExpansionError("unsupported_plan", "/status")
    # Materialize program-generated defaults as explicit contract fields before
    # entering the production router, whose validation checks supplied fields.
    return ProcessGraph.model_validate(_Builder(plan).build().model_dump())


class _Builder:
    def __init__(self, plan):
        self.plan = plan
        self.graph = ProcessGraph(schema_version="1.1", notation="bpmn", metadata={"title": plan.title})
        self.lanes = {}
        self.pending = {}
        self.count = 0

    def fail(self, code, path):
        raise ExpansionError(code, path)

    def lane(self, key, scope, path):
        if (scope is not None or not self.lanes) and key is not None:
            self.fail("invalid_plan_lane", path)
        if scope is None and self.lanes and key not in self.lanes:
            self.fail("invalid_plan_lane", path)
        return self.lanes.get(key)

    def node(self, kind, label, lane, scope, path, attributes=None):
        if label is not None and not label.strip():
            self.fail("invalid_plan_schema", path)
        node = ProcessGraphNode(id=f"N_{len(self.graph.nodes)+1:06}", kind=kind, label=label,
            lane_id=self.lane(lane, scope, path), scope_id=scope, attributes=attributes or {})
        self.graph.nodes.append(node)
        return node.id

    def edge(self, source, target, condition=None, default=False):
        pending = self.pending.pop(source, None)
        if pending:
            condition, block = pending
        edge = ProcessGraphEdge(id=f"E_{len(self.graph.edges)+1:06}", source=source, target=target,
                                condition=condition, is_default=default)
        self.graph.edges.append(edge)
        if pending:
            block.exit_edge_id = edge.id
        return edge.id

    def sequence(self, steps, scope, path, depth=0, context="main"):
        first = last = None
        for index, step in enumerate(steps):
            start, end = self.step(step, scope, f"{path}/{index}", depth, context)
            if last:
                self.edge(last, start)
            first, last = first or start, end
        return first, last

    def flow(self, flow, scope, path):
        start = self.node("start_event", flow.start.name, flow.start.lane, scope, path+"/start")
        first, last = self.sequence(flow.steps, scope, path+"/steps", context="sub" if scope else "main")
        end = self.node("end_event", flow.end.name, flow.end.lane, scope, path+"/end")
        self.edge(start, first)
        self.edge(last, end)

    def step(self, step, scope, path, depth, context):
        self.count += 1
        if self.count > 1000:
            self.fail("plan_expansion_limit", path)
        kind = step.type
        if kind in {"activity", "unresolved"}:
            attributes = {}
            name = step.name
            if kind == "unresolved":
                name += "（待完善）"
                attributes["generation_plan_documentation"] = f"{step.known_content}\n{step.question}\n{path}"
            node = self.node("activity", name, step.lane, scope, path, attributes)
            return node, node
        if kind == "subprocess":
            if context != "main" or depth:
                self.fail("unsupported_plan_combination", path)
            node = self.node("sub_process", step.name, step.lane, scope, path)
            self.flow(step.flow, node, path+"/flow")
            return node, node
        if kind == "loop":
            if context != "main" or depth:
                self.fail("unsupported_plan_combination", path)
            if not step.exit_condition.strip():
                self.fail("missing_loop_exit", path+"/exit_condition")
            if not step.continue_condition.strip():
                self.fail("invalid_plan_schema", path+"/continue_condition")
            if sum(s.type == "xor" for s in step.body) > 1:
                self.fail("unsupported_plan_combination", path+"/body")
            offset = len(self.graph.nodes)
            entry = self.node("xor_gateway", None, step.entry_lane, scope, path+"/entry_lane")
            first, last = self.sequence(step.body, scope, path+"/body", context="loop")
            decision = self.node("xor_gateway", None, step.decision_lane, scope, path+"/decision_lane")
            self.edge(entry, first)
            self.edge(last, decision)
            back = self.edge(decision, entry, step.continue_condition)
            block = self.block("loop", entry, decision, offset, scope)
            block.return_edge_id = back
            self.pending[decision] = (step.exit_condition, block)
            return entry, decision
        if depth >= 2 or context == "or" or (context == "loop" and (kind != "xor" or depth)):
            self.fail("unsupported_plan_combination", path)
        if kind == "or" and (context != "main" or depth):
            self.fail("unsupported_plan_combination", path)
        defaults = sum(getattr(b, "kind", None) == "default" for b in step.branches)
        if defaults > 1 or (kind == "or" and defaults != 1):
            self.fail("invalid_plan_default", path+"/branches")
        if sum(not b.steps for b in step.branches) > 1:
            self.fail("unsupported_plan_combination", path+"/branches")
        offset = len(self.graph.nodes)
        entry = self.node(kind+"_gateway", None, step.split_lane, scope, path+"/split_lane")
        exits = []
        for index, branch in enumerate(step.branches):
            condition = getattr(branch, "condition", None)
            if condition is not None and not condition.strip():
                self.fail("invalid_plan_schema", f"{path}/branches/{index}/condition")
            child_context = "or" if kind == "or" else context
            first, last = self.sequence(branch.steps, scope, f"{path}/branches/{index}/steps", depth+1, child_context)
            default = getattr(branch, "kind", None) == "default"
            if first:
                self.edge(entry, first, condition, default)
            exits.append((last, condition, default))
        merge = self.node(kind+"_gateway", None, step.merge_lane, scope, path+"/merge_lane")
        for last, condition, default in exits:
            self.edge(last or entry, merge, None if last else condition, False if last else default)
        self.block(kind, entry, merge, offset, scope)
        return entry, merge

    def block(self, kind, entry, exit_id, offset, scope):
        block = ProcessGraphBlock(id=f"B_{len(self.graph.blocks)+1:06}", kind=kind,
            entry_id=entry, exit_id=exit_id, scope_id=scope,
            member_node_ids=[n.id for n in self.graph.nodes[offset:] if n.scope_id == scope])
        self.graph.blocks.append(block)
        return block

    def build(self):
        if len(self.plan.lanes) == 1:
            self.fail("invalid_plan_lane", "/lanes")
        for index, lane in enumerate(self.plan.lanes):
            if lane.key in self.lanes or len(lane.name) > 200:
                self.fail("invalid_plan_lane", f"/lanes/{index}")
            lane_id = f"L_{index+1:06}"
            self.lanes[lane.key] = lane_id
            self.graph.lanes.append(ProcessGraphLane(id=lane_id, name=lane.name))
        self.flow(self.plan.flow, None, "/flow")
        return self.graph
