"""Opt-in technical recovery only; no model, fuzzy roles or semantic rewrite."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Callable
from pydantic import ValidationError
from app.services.process_graph_to_bpmn import convert_process_graph_to_bpmn, ProcessGraphToBpmnError
from app.services.process_library import validate_bpmn_xml, BpmnValidationError
from app.services.process_representation import validate_process_graph
from evaluation.generation.plan_expander import expand_plan, ExpansionError
from evaluation.generation.plan_types import DRAFT_ADAPTER, Plan

POLICY_VERSION = 'bounded-plan-repair-1'
MAX_SYNTAX_CHARS = 8192
MAX_SYNTAX_POSITIONS = 1024


@dataclass(frozen=True)
class RepairPolicy:
    json_closer: bool = False
    explicit_lanes: bool = False

    def __post_init__(self):
        if type(self.json_closer) is not bool or type(self.explicit_lanes) is not bool:
            raise ValueError('Repair switches must be explicit booleans')


@dataclass
class RepairResult:
    status: str
    reason: str
    original_error: str = ''
    rule: str = ''
    payload: dict | None = None
    changes: list[dict] = field(default_factory=list)
    candidate_count: int = 0
    raw_sha256: str = ''
    repaired_sha256: str = ''

    def evidence(self) -> dict:
        return {'status': self.status, 'reason': self.reason, 'original_error': self.original_error,
                'rule': self.rule, 'changes': self.changes, 'candidate_count': self.candidate_count,
                'raw_sha256': self.raw_sha256, 'repaired_sha256': self.repaired_sha256, 'policy': POLICY_VERSION}


class DeliveryFailure(ValueError):
    def __init__(self, stage: str, code: str):
        self.stage, self.code = stage, code
        super().__init__(code)


def validate_delivery(payload: dict):
    """Compose existing validators; do not weaken their rules."""
    try: parsed = DRAFT_ADAPTER.validate_python(payload)
    except ValidationError as exc: raise DeliveryFailure('schema', 'invalid_plan_schema') from exc
    if not isinstance(parsed, Plan): raise DeliveryFailure('unsupported', 'unsupported_plan')
    try: graph = expand_plan(payload)
    except ExpansionError as exc: raise DeliveryFailure('expansion', exc.code) from exc
    if any(r.status != 'passed' for r in validate_process_graph(graph)):
        raise DeliveryFailure('graph', 'invalid_process_graph')
    try:
        xml = convert_process_graph_to_bpmn(graph)
        validate_bpmn_xml(xml)
    except (ProcessGraphToBpmnError, BpmnValidationError) as exc:
        raise DeliveryFailure('bpmn', getattr(exc, 'code', 'invalid_bpmn_xml')) from exc
    return graph, xml


def _closing_positions(raw: str) -> tuple[list[int], str] | None:
    if len(raw) > MAX_SYNTAX_CHARS: return None
    positions, braces, brackets = [], 0, 0
    quoted = escaped = False
    for i, ch in enumerate(raw):
        if quoted:
            if escaped: escaped = False
            elif ch == '\\': escaped = True
            elif ch == '"': quoted = False
            continue
        positions.append(i)
        if ch == '"': quoted = True
        elif ch == '{': braces += 1
        elif ch == '}': braces -= 1
        elif ch == '[': brackets += 1
        elif ch == ']': brackets -= 1
    if quoted: return None
    positions.append(len(raw))
    if len(positions) > MAX_SYNTAX_POSITIONS: return None
    if (braces, brackets) == (1, 0): return positions, '}'
    if (braces, brackets) == (0, 1): return positions, ']'
    return None


def _syntax(raw: str, parse: Callable[[str], dict]) -> RepairResult:
    search = _closing_positions(raw)
    if search is None:
        return RepairResult('rejected', 'not_one_missing_closer_or_search_limit', rule='single_closer')
    positions, token = search
    valid, checked = {}, set()
    for i in positions:
        candidate = raw[:i] + token + raw[i:]
        try:
            value = parse(candidate)
            canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            if canonical in checked: continue
            checked.add(canonical)
            validate_delivery(value)
        except (ValueError, TypeError, RecursionError): continue
        valid[canonical] = (value, i)
        if len(valid) > 1:
            return RepairResult('rejected', 'ambiguous_complete_valid_candidates', rule='single_closer', candidate_count=len(valid))
    if len(valid) != 1: return RepairResult('rejected', 'no_complete_valid_candidate', rule='single_closer')
    value, i = next(iter(valid.values()))
    return RepairResult('applied', 'one_distinct_complete_valid_candidate', rule='single_closer', payload=value,
        changes=[{'operation': 'insert_closing_token', 'character_position': i, 'token': token}], candidate_count=1)


def _role_key(value: str) -> str:
    return re.sub(r'[ _-]+', ' ', value.strip()).casefold()


def _source_roles(query: str) -> tuple[dict[str, str], dict[str, str]] | None:
    """Only explicit English declarations; never infer aliases or pronouns."""
    sentences = [s.strip().rstrip('.!?').strip() for s in re.split(r'(?<=[.!?])\s+', query.strip())]
    declarations = []
    count_words = {'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6}
    for s in sentences:
        if (re.search(r'\b(start|end|lanes?|roles?|owners?|ownership)\b', s, re.I)
                and re.search(r'\b(may|might|maybe|perhaps|either|unknown|unspecified|unclear|unassigned|possibly|unless|except|not)\b', s, re.I)):
            return None
    for s in sentences:
        match = re.fullmatch(r'Use (.+?) lanes in (?:a single|one|the) workflow', s, re.I)
        count = None
        if match: names = match.group(1)
        else:
            match = re.fullmatch(r'Model (?:one|a) workflow with (\d+|two|three|four|five|six) lanes: (.+)', s, re.I)
            if not match: continue
            count = int(match.group(1)) if match.group(1).isdigit() else count_words[match.group(1).lower()]
            names = match.group(2)
        parts = re.split(r',\s*(?:and\s+)?|\s+and\s+', names)
        if not 2 <= len(parts) <= 20 or count is not None and count != len(parts): return None
        if any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9 _-]{0,79}', n.strip()) for n in parts): return None
        roles = {_role_key(n): n.strip() for n in parts}
        if len(roles) != len(parts): return None
        declarations.append(roles)
    if len(declarations) != 1: return None
    roles = declarations[0]
    owners: dict[str, set[str]] = {'start': set(), 'end': set()}
    for s in sentences:
        match = re.fullmatch(r'(?:The )?([A-Za-z][A-Za-z0-9 _-]{0,79}?) owns (.+)', s, re.I)
        if not match: continue
        owner, objects = _role_key(match.group(1)), match.group(2).casefold()
        targets = []
        if re.fullmatch(r'(?:the|its) start and end(?: events)?', objects): targets = ['start', 'end']
        elif re.fullmatch(r'(?:the|its) start, end, parallel split and parallel join', objects): targets = ['start', 'end']
        elif re.fullmatch(r'(?:the|its) start(?: event)?', objects): targets = ['start']
        elif re.fullmatch(r'(?:the|its) end(?: event)?', objects): targets = ['end']
        elif re.search(r'\b(start|end)\b', objects): return None
        if targets and owner not in roles: return None
        for target in targets: owners[target].add(owner)
    if any(len(v) > 1 for v in owners.values()): return None
    return roles, {k: next(iter(v)) for k, v in owners.items() if v}


def _main_references(payload: dict) -> set[str] | None:
    references = set()
    def walk(value, scoped=False):
        if isinstance(value, dict):
            for k, v in value.items():
                if k in {'lane', 'split_lane', 'merge_lane', 'entry_lane', 'decision_lane'}:
                    if scoped and v is not None: raise ValueError('scoped_lane_not_repaired')
                    if not scoped:
                        if v is None: raise ValueError('non_endpoint_assignment_missing')
                        references.add(v)
                elif k == 'flow' and value.get('type') == 'subprocess': walk(v, True)
                else: walk(v, scoped)
        elif isinstance(value, list):
            for v in value: walk(v, scoped)
    try:
        walk(payload['flow']['steps'])
        references.update(v['lane'] for v in [payload['flow']['start'], payload['flow']['end']] if v['lane'] is not None)
    except ValueError: return None
    return references


def _lanes(payload: dict, query: str) -> RepairResult:
    source, references = _source_roles(query), _main_references(payload)
    reject = lambda reason: RepairResult('rejected', reason, rule='explicit_lane_completion')
    if source is None or references is None: return reject('source_or_assignment_not_explicit')
    roles, owners = source
    normalized = {_role_key(k): k for k in references}
    if len(normalized) != len(references) or set(normalized) != set(roles): return reject('role_mapping_not_one_to_one')
    existing = {}
    for lane in payload['lanes']:
        k = lane['key']
        if k in existing or k not in references or _role_key(lane['name']) != _role_key(k):
            return reject('conflicting_existing_declaration')
        existing[k] = lane
    candidate, changes = copy.deepcopy(payload), []
    for role, name in roles.items():
        k = normalized[role]
        if k not in existing: candidate['lanes'].append({'key': k, 'name': name})
    if candidate['lanes'] != payload['lanes']:
        changes.append({'operation': 'complete_declarations', 'path': '/lanes', 'value': candidate['lanes']})
    for endpoint in ['start', 'end']:
        current = payload['flow'][endpoint]['lane']
        owner = normalized[owners[endpoint]] if endpoint in owners else None
        if current is not None:
            if owner is not None and owner != current: return reject('existing_owner_conflicts_with_source')
        else:
            if owner is None: return reject('endpoint_owner_not_explicit')
            candidate['flow'][endpoint]['lane'] = owner
            changes.append({'operation': 'complete_endpoint', 'path': f'/flow/{endpoint}/lane', 'value': owner})
    if not changes: return reject('no_allowed_completion')
    try: validate_delivery(candidate)
    except DeliveryFailure: return reject('completion_still_invalid')
    return RepairResult('applied', 'explicit_one_to_one_source_completion', rule='explicit_lane_completion',
        payload=candidate, changes=changes, candidate_count=1)


def attempt_repair(raw: str, query: str, *, parse: Callable[[str], dict], policy: RepairPolicy,
                   finish_reason: str = 'stop') -> RepairResult:
    if not (policy.json_closer or policy.explicit_lanes): return RepairResult('disabled', 'policy_disabled')
    if finish_reason != 'stop': return RepairResult('rejected', 'incomplete_generation')
    try: payload = parse(raw)
    except (ValueError, TypeError, RecursionError): failure = DeliveryFailure('json', 'invalid_model_json')
    else:
        try: validate_delivery(payload)
        except DeliveryFailure as exc: failure = exc
        else: return RepairResult('not_attempted', 'original_delivery_valid')
    if failure.stage == 'json' and policy.json_closer: result = _syntax(raw, parse)
    elif failure.stage == 'expansion' and failure.code == 'invalid_plan_lane' and policy.explicit_lanes:
        result = _lanes(payload, query)
    else: result = RepairResult('rejected', 'outside_allowed_repair_scope')
    result.original_error = failure.code
    result.raw_sha256 = hashlib.sha256(raw.encode('utf-8')).hexdigest()
    if result.payload is not None:
        result.repaired_sha256 = hashlib.sha256(json.dumps(result.payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
    return result
