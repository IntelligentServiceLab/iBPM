"""Small, independent BPMN control-flow adapter for the repository MaD dialect."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import Literal
from xml.etree import ElementTree as ET

BPMN = "http://www.omg.org/spec/BPMN/20100524/MODEL"
NS = "{" + BPMN + "}"
GATEWAYS = {"exclusiveGateway": ("XOR", "X"), "parallelGateway": ("AND", "+"),
            "inclusiveGateway": ("OR", "O")}
TASKS = {"task", "userTask", "manualTask", "serviceTask", "sendTask", "receiveTask"}
NODES = TASKS | set(GATEWAYS) | {"startEvent", "endEvent"}
METADATA = {"documentation", "extensionElements", "laneSet", "lane", "flowNodeRef",
            "incoming", "outgoing", "conditionExpression", "textAnnotation", "text",
            "association", "group", "category", "categoryValue"}


@dataclass(frozen=True)
class BpmnToDotResult:
    dot: str | None
    status: Literal["success", "unsupported", "invalid"]
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


def convert_bpmn_to_dot(bpmn_xml: str) -> BpmnToDotResult:
    """Convert one process without consulting files, DI, or proprietary source IDs.

    Unsupported/invalid inputs never return partial DOT. This is a control-flow
    projection, not an executable BPMN serializer or a complete BPMN validator.
    """
    warnings: list[str] = []

    def fail(status: Literal["unsupported", "invalid"], *errors: str) -> BpmnToDotResult:
        return BpmnToDotResult(None, status, tuple(warnings), tuple(errors))

    if len(bpmn_xml.encode("utf-8")) > 2_000_000:
        return fail("invalid", "XML exceeds 2 MB limit")
    if "<!DOCTYPE" in bpmn_xml.upper() or "<!ENTITY" in bpmn_xml.upper():
        return fail("invalid", "DTD/entity declarations are not accepted")
    try:
        root = ET.fromstring(bpmn_xml)
    except ET.ParseError as exc:
        return fail("invalid", f"Malformed XML: {exc}")
    if root.tag not in {NS + "definitions", NS + "process"}:
        return fail("invalid", "Expected BPMN definitions or process with the BPMN MODEL namespace")
    processes = list(root.iter(NS + "process"))
    if len(processes) != 1:
        return fail("unsupported", "Exactly one BPMN process is required")
    participants = list(root.iter(NS + "participant"))
    if len(participants) > 1 or list(root.iter(NS + "messageFlow")):
        return fail("unsupported", "Multiple pools/message flows are not supported")
    if participants and participants[0].get("processRef") != processes[0].get("id"):
        return fail("invalid", "Pool does not reference the selected process")

    # Inspect semantic children recursively, but never interpret vendor extensions.
    allowed = NODES | METADATA | {"definitions", "process", "sequenceFlow", "collaboration", "participant"}
    unsupported: list[str] = []

    def inspect(element: ET.Element) -> None:
        if not element.tag.startswith(NS):
            return  # Diagram interchange / vendor metadata is not control flow.
        kind = element.tag[len(NS):]
        if kind not in allowed:
            unsupported.append(f"Unsupported BPMN element: {kind} ({element.get('id', '')})")
        if kind == "extensionElements":
            warnings.append("Extension metadata ignored; execution semantics are not represented")
            return
        if element.get("isForCompensation") == "true" or element.get("instantiate") == "true":
            unsupported.append(f"Unsupported activity semantics: {element.get('id', '')}")
        for child in element:
            inspect(child)

    inspect(root)
    if unsupported:
        return fail("unsupported", *unsupported)
    if list(root.iter(NS + "laneSet")):
        warnings.append("Lane grouping ignored; no role mapping")
    if any(list(root.iter(NS + tag)) for tag in ("textAnnotation", "association", "group")):
        warnings.append("Annotations/associations/groups ignored")
    if participants:
        warnings.append("Single pool grouping ignored")
    process = processes[0]
    nodes = [e for e in process if e.tag.removeprefix(NS) in NODES]
    flows = list(process.findall(NS + "sequenceFlow"))
    identified = [e for e in root.iter() if e.get("id")]
    ids = [e.get("id") for e in identified]
    if len(ids) != len(set(ids)) or any(not e.get("id") for e in nodes + flows):
        return fail("invalid", "Missing or duplicate node/flow IDs")
    by_id = {e.attrib["id"]: e for e in nodes}
    if not nodes or not flows:
        return fail("invalid", "Process must contain nodes and sequence flows")
    incoming: Counter[str] = Counter()
    outgoing: Counter[str] = Counter()
    for flow in flows:
        source, target = flow.get("sourceRef"), flow.get("targetRef")
        if source not in by_id or target not in by_id:
            return fail("invalid", f"Dangling sequence flow: {flow.get('id')}")
        outgoing[source] += 1
        incoming[target] += 1
    starts = [e.attrib["id"] for e in nodes if e.tag == NS + "startEvent"]
    ends = [e.attrib["id"] for e in nodes if e.tag == NS + "endEvent"]
    if not starts or not ends or any(incoming[s] for s in starts) or any(outgoing[e] for e in ends):
        return fail("invalid", "Require plain start/end events with valid flow directions")
    for reverse, seeds in ((False, starts), (True, ends)):
        adjacency: dict[str, list[str]] = {key: [] for key in by_id}
        for flow in flows:
            s, t = flow.attrib["sourceRef"], flow.attrib["targetRef"]
            adjacency[t if reverse else s].append(s if reverse else t)
        visited, pending = set(seeds), list(seeds)
        while pending:
            for target in adjacency[pending.pop()]:
                if target not in visited:
                    visited.add(target)
                    pending.append(target)
        if visited != set(by_id):
            return fail("invalid", "Every node must be reachable from a start and able to reach an end")

    quote = lambda value: json.dumps(value, ensure_ascii=False)
    lines = ["digraph process {", "\tgraph [rankdir=LR]"]
    used: set[str] = set()
    entry: dict[str, str] = {}
    exit_: dict[str, str] = {}

    def emit(name: str, attrs: str) -> str:
        unique, count = name, 2
        while unique in used:
            unique, count = f"{name}__{count}", count + 1
        if unique != name:
            warnings.append(f"Duplicate/reserved DOT name disambiguated: {name}")
            if attrs == "shape=box":
                attrs += f" label={quote(name)}"
        used.add(unique)
        lines.append(f"\t{quote(unique)} [{attrs}]")
        return unique

    # Reserve event/gateway names before business names to prevent collisions.
    ordered = [e for e in nodes if e.tag.removeprefix(NS) not in TASKS]
    ordered += [e for e in nodes if e.tag.removeprefix(NS) in TASKS]
    for index, node in enumerate(ordered, 1):
        key, kind = node.attrib["id"], node.tag[len(NS):]
        name = node.get("name", "").strip()
        if kind in TASKS:
            if not name:
                name = key
                warnings.append(f"Unnamed task uses BPMN ID: {key}")
            if kind != "task":
                warnings.append(f"Task subtype {kind} represented as ordinary task: {key}")
            if name.upper() in {"X", "O", "+"} or re.search(
                r"(?:^|_)(?:XOR|AND|OR)_(?:SPLIT|JOIN|GATEWAY)(?:_|--|$)", name.upper()
            ):
                return fail("unsupported", f"Task name conflicts with MaD gateway convention: {name}")
            entry[key] = exit_[key] = emit(name, "shape=box")
        elif kind in {"startEvent", "endEvent"}:
            base = "START_NODE" if kind == "startEvent" else "END_NODE"
            shape = "circle width=0.3" if kind == "startEvent" else "doublecircle width=0.2"
            entry[key] = exit_[key] = emit(base, f"label={quote(name)} shape={shape}")
        else:
            prefix, label = GATEWAYS[kind]
            attrs = f"label={quote(label)} fixedsize=true shape=diamond width=0.5"
            mixed = incoming[key] > 1 and outgoing[key] > 1
            role = "JOIN" if incoming[key] > 1 else "SPLIT"
            entry[key] = exit_[key] = emit(f"{prefix}_{role}_{index}", attrs)
            if name:
                warnings.append(f"Gateway name omitted in favor of MaD type marker: {key}: {name}")
            if mixed:
                exit_[key] = emit(f"{prefix}_SPLIT_{index}", attrs)
                lines.append(f"\t{quote(entry[key])} -> {quote(exit_[key])}")
                warnings.append(f"Mixed gateway expanded into join then split: {key}")
    for node in nodes:
        default = node.get("default")
        if default and not any(f.get("id") == default and f.get("sourceRef") == node.get("id") for f in flows):
            return fail("invalid", f"Invalid default flow reference: {node.get('id')}")
    for flow in flows:
        source, target = flow.attrib["sourceRef"], flow.attrib["targetRef"]
        attrs = []
        name = flow.get("name", "")
        condition_node = flow.find(NS + "conditionExpression")
        condition = "" if condition_node is None else "".join(condition_node.itertext()).strip()
        default = by_id[source].get("default") == flow.get("id")
        label = name or condition or ("default" if default else "")
        # Model2Text keeps only label: keep both supplied pieces on the edge.
        if name and condition and name != condition:
            label = f"{name} | {condition}"
        if default and label != "default":
            label = f"{label} | default"
        if label:
            attrs.append(f"label={quote(label)}")
        if condition:
            attrs.append(f"condition={quote(condition)}")
        if default:
            attrs.append('default="true"')
            warnings.append(f"Default branch marked; model understanding is unverified: {flow.get('id')}")
        suffix = " [" + " ".join(attrs) + "]" if attrs else ""
        lines.append(f"\t{quote(exit_[source])} -> {quote(entry[target])}{suffix}")
    lines.append("}")
    return BpmnToDotResult("\n".join(lines) + "\n", "success", tuple(dict.fromkeys(warnings)))
