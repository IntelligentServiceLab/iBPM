"""Evaluate saved raw Plan JSON files offline. Never repairs outputs or calls models."""
import argparse
import json
from collections import Counter
from pathlib import Path

from app.services.process_graph_to_bpmn import convert_process_graph_to_bpmn
from app.services.process_library import validate_bpmn_xml
from app.services.process_representation import validate_process_graph
from evaluation.generation.plan_expander import expand_plan
from evaluation.generation.plan_types import DRAFT_ADAPTER, Plan


def evaluate(raw):
    result = {'semantic_review': 'not_executed'}
    stage = 'json'
    try:
        payload = json.loads(raw)
        result[stage] = 'passed'
        stage = 'fields'
        plan = DRAFT_ADAPTER.validate_python(payload)
        result[stage] = 'passed'
        if not isinstance(plan, Plan):
            return {**result, 'result': 'unsupported'}
        stage = 'expansion'
        graph = expand_plan(payload)
        result[stage] = 'passed'
        stage = 'graph'
        if any(r.status != 'passed' for r in validate_process_graph(graph)):
            return {**result, 'result': 'failed', 'failed_stage': stage}
        result[stage] = 'passed'
        stage = 'bpmn'
        validate_bpmn_xml(convert_process_graph_to_bpmn(graph))
        result[stage] = 'passed'
        return {**result, 'result': 'technical_passed',
                'gold_admitted': False}
    except Exception as exc:  # noqa: BLE001 - stage failure retained, never repaired
        return {**result, 'result': 'failed', 'failed_stage': stage, 'error': type(exc).__name__}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True, help='Directory of raw model output .txt files')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    rows = [{'file': str(p), **evaluate(p.read_text(encoding='utf-8'))}
            for p in sorted(args.input.glob('*.txt'))]
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump({'attempted': len(rows), 'counts': dict(Counter(r['result'] for r in rows)),
                   'rows': rows}, stream, ensure_ascii=False, indent=2)
