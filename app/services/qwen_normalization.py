"""Conservative Qwen-only normalization; never rewrite graph topology or business text."""
from copy import deepcopy
import hashlib
import json


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()


def normalize(payload):
    result = deepcopy(payload)
    rules = []
    if not isinstance(result, dict):
        return result, rules
    edges, nodes, blocks = (result.get(key) for key in ('edges', 'nodes', 'blocks'))
    if not all(isinstance(value, list) for value in (edges, nodes, blocks)):
        return result, rules
    for edge in edges:
        if isinstance(edge, dict) and isinstance(edge.get('condition'), str) and not edge['condition'].strip():
            edge['condition'] = None
            rules.append('empty_condition')
    for block in blocks:
        if isinstance(block, dict) and isinstance(block.get('member_node_ids'), list) and all(isinstance(v, str) for v in block['member_node_ids']):
            ordered = sorted(block['member_node_ids'])
            if ordered != block['member_node_ids']:
                block['member_node_ids'] = ordered
                rules.append('member_order')
    # Only infer metadata for flat, explicit, acyclic XOR/AND graphs. Existing declarations
    # are authoritative: any conflicting/malformed declaration disables inference entirely.
    if not all(isinstance(n, dict) and isinstance(n.get('id'), str) for n in nodes):
        return result, sorted(set(rules))
    by_id = {n['id']: n for n in nodes}
    if len(by_id) != len(nodes) or len(nodes) > 200:
        return result, sorted(set(rules))
    if any(n.get('scope_id') or n.get('kind') in {'or_gateway', 'sub_process'} for n in nodes):
        return result, sorted(set(rules))
    outgoing = {key: [] for key in by_id}
    incoming = {key: [] for key in by_id}
    for edge in edges:
        if not isinstance(edge, dict) or edge.get('source') not in by_id or edge.get('target') not in by_id:
            return result, sorted(set(rules))
        outgoing[edge['source']].append(edge['target'])
        incoming[edge['target']].append(edge['source'])
    degree = {key: len(value) for key, value in incoming.items()}
    pending = [key for key, value in degree.items() if not value]
    order = []
    while pending:
        key = pending.pop()
        order.append(key)
        for target in outgoing[key]:
            degree[target] -= 1
            if not degree[target]:
                pending.append(target)
    if len(order) != len(nodes):
        return result, sorted(set(rules))
    candidates = []
    for start in order:
        kind = by_id[start].get('kind')
        if kind not in {'xor_gateway', 'and_gateway'} or len(outgoing[start]) < 2 or len(incoming[start]) != 1:
            continue
        matches = []
        for end in order:
            if end == start or by_id[end].get('kind') != kind or len(incoming[end]) < 2 or len(outgoing[end]) != 1:
                continue
            members = {start, end}
            paths = []
            valid = True
            for branch in outgoing[start]:
                visited, stack = set(), [branch]
                while stack:
                    key = stack.pop()
                    if key == end or key in visited:
                        continue
                    visited.add(key)
                    if not outgoing[key] or by_id[key].get('kind') != 'activity':
                        valid = False
                        break
                    stack.extend(outgoing[key])
                if not valid or any(visited & prior for prior in paths):
                    valid = False
                    break
                paths.append(visited)
                members.update(visited)
            if valid and all(all(source in members for source in incoming[key]) for key in members - {start}) and all(all(target in members for target in outgoing[key]) for key in members - {end}):
                matches.append((start, end, kind, members))
        if len(matches) == 1:
            candidates.append(matches[0])
    for block in blocks:
        if not isinstance(block, dict) or not any(block.get('entry_id') == start and block.get('exit_id') == end and block.get('kind') == kind.split('_')[0] and set(block.get('member_node_ids', [])) == members for start, end, kind, members in candidates):
            return result, sorted(set(rules))
    used = {item.get('id') for item in nodes + edges + blocks if isinstance(item, dict)}
    for start, end, kind, members in candidates:
        if any(block.get('entry_id') == start for block in blocks):
            continue
        key = 'b_normalized_' + hashlib.sha256((start + ':' + end).encode()).hexdigest()[:16]
        if key in used:
            continue
        blocks.append(dict(id=key, kind=kind.split('_')[0], scope_id=None, entry_id=start, exit_id=end,
                           member_node_ids=sorted(members), return_edge_id=None, exit_edge_id=None))
        rules.append('infer_explicit_branch')
    return result, sorted(set(rules))
