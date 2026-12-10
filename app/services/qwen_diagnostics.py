"""Read-only, independent checks for Qwen correction, never an acceptance gate.

The shared converter remains authoritative. Do not infer pairing, reachability,
branch membership or semantic intent from a graph with broken prerequisites.
"""
from collections import Counter
import json


DIAGNOSTICS_VERSION = 'qwen-structure-diagnostics-1'
MAX_FEEDBACK_CHARS = 24000


def collect_structure_issues(graph):
    nodes = {node.id: node for node in graph.nodes}
    unique_nodes = len(nodes) == len(graph.nodes)
    valid_edges = (unique_nodes and len({e.id for e in graph.edges}) == len(graph.edges)
                   and all(e.source in nodes and e.target in nodes
                           and nodes[e.source].scope_id == nodes[e.target].scope_id for e in graph.edges))
    incoming = {key: [] for key in nodes}
    outgoing = {key: [] for key in nodes}
    if valid_edges:
        for edge in graph.edges:
            incoming[edge.target].append(edge)
            outgoing[edge.source].append(edge)
    issues = []

    def add(code, path, actual, expected, *, node_id=None, block_id=None, edges=()):
        related = list(edges)
        issues.append(dict(code=code, path=path, node_id=node_id, block_id=block_id,
                           block_ids=[b.id for b in graph.blocks if node_id in {b.entry_id, b.exit_id}],
                           actual=actual, expected=expected,
                           related_edges=[dict(id=e.id, source=e.source, target=e.target)
                                          for e in related[:12]],
                           related_edge_count=len(related)))

    for index, edge in enumerate(graph.edges):
        for field in ('source', 'target'):
            if getattr(edge, field) not in nodes:
                add('unknown_node_reference', f'edges.{index}.{field}', getattr(edge, field),
                    'Reference an existing node; preserve requested activities.', edges=[edge])

    # IDs are checked before any interpretation of ambiguous references.
    for collection in ('nodes', 'edges', 'blocks'):
        values = getattr(graph, collection)
        counts = Counter(item.id for item in values)
        for index, item in enumerate(values):
            if counts[item.id] > 1:
                add('duplicate_id', f'{collection}.{index}.id', item.id, 'IDs must be unique.')
    if not unique_nodes:
        return issues

    for index, block in enumerate(graph.blocks):
        expected_kind = {'xor': 'xor_gateway', 'and': 'and_gateway',
                         'or': 'or_gateway', 'loop': 'xor_gateway'}[block.kind]
        for field in ('entry_id', 'exit_id'):
            node_id = getattr(block, field)
            node = nodes.get(node_id)
            if node is None or node.kind != expected_kind:
                related = incoming[node_id] + outgoing[node_id] if valid_edges and node else []
                add('invalid_block_gateways', f'blocks.{index}.{field}',
                    {'id': node_id, 'kind': node.kind if node else None},
                    f'{block.kind} block requires an existing {expected_kind} at {field}. '
                    'Preserve any activity; insert a separate gateway rather than changing the activity kind.',
                    node_id=node_id, block_id=block.id, edges=related)

    if not valid_edges:
        return issues
    for index, node in enumerate(graph.nodes):
        inc, out = len(incoming[node.id]), len(outgoing[node.id])
        related = incoming[node.id] + outgoing[node.id]
        actual = {'kind': node.kind, 'incoming': inc, 'outgoing': out}
        if node.kind in {'activity', 'sub_process'} and (inc, out) != (1, 1):
            add('invalid_activity_degree', f'nodes.{index}', actual,
                'Activity requires 1 incoming and 1 outgoing. Preserve activity; use explicit gateways for branching.',
                node_id=node.id, edges=related)
        elif node.kind.endswith('gateway') and not ((inc == 1 and out >= 2) or (inc >= 2 and out == 1)):
            add('invalid_gateway_degree', f'nodes.{index}', actual,
                'Split: 1 incoming, >=2 outgoing. Merge: >=2 incoming, 1 outgoing. '
                'Consecutive parallel stages require distinct merge and split gateways linked by a sequence flow.',
                node_id=node.id, edges=related)

        # Conditions depend on an unambiguous, correctly typed branch entry.
        matches = [b for b in graph.blocks if node.id in {b.entry_id, b.exit_id}]
        if len(matches) != 1:
            continue
        block = matches[0]
        if block.kind == 'loop' or block.entry_id != node.id or node.kind != f'{block.kind}_gateway':
            continue
        exits = outgoing[node.id]
        defaults = [e for e in exits if e.is_default]
        if node.kind in {'xor_gateway', 'or_gateway'} and (
                len(defaults) > 1 or (node.kind == 'or_gateway' and len(defaults) != 1)):
            add('invalid_default_flow', f'nodes.{index}', {'default_count': len(defaults)},
                'XOR permits at most one default; OR requires exactly one under the current converter contract. '
                'Do not invent or alter a business condition to satisfy this rule.',
                node_id=node.id, block_id=block.id, edges=exits)
        for edge in exits:
            invalid = ((edge.condition or edge.is_default) if node.kind == 'and_gateway' else
                       (bool((edge.condition or '').strip()) if edge.is_default else not (edge.condition or '').strip()))
            if invalid:
                edge_index = next(i for i, e in enumerate(graph.edges) if e is edge)
                add('invalid_branch_conditions', f'edges.{edge_index}',
                    {'condition': edge.condition, 'is_default': edge.is_default},
                    'AND exits have no condition/default. XOR/OR defaults have no condition; '
                    'non-default exits need nonempty conditions. Preserve business meaning.',
                    node_id=node.id, block_id=block.id, edges=[edge])
    return issues


def bounded_feedback(issues):
    """Bound payload without cutting JSON or silently truncating diagnostic fields."""
    kept = []
    for issue in issues[:40]:
        if len(json.dumps(kept + [issue], ensure_ascii=True)) > MAX_FEEDBACK_CHARS - 256:
            break
        kept.append(issue)
    if len(kept) < len(issues):
        kept.append({'code': 'diagnostics_omitted', 'count': len(issues) - len(kept),
                     'rule': 'Additional independent issues were omitted by the feedback budget.'})
    return kept
