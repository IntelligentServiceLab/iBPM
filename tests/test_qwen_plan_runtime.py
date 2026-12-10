"""Isolated API integration, authored references and single-send failures; no network."""
import json
from copy import deepcopy

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.schemas import GenerationRequest
from app.services.generation import GenerationRouter
from evaluation.generation.plan_provider import PlanEvaluationProvider, runtime_plan_prompt
from evaluation.generation.reviewed_examples import activity, branch, gateway, pair
from scripts.accept_qwen_recovery import CASES


def reference(case):
    if case == 'parallel-receivables':
        steps = [activity("Record buyer details"), activity("Obtain approval for post-credit-check review")]
        for names in [('Check payment terms', 'Generate invoice', 'Send invoice through accounting software'),
                      ('Arrange monthly contact', 'Record activity digitally'),
                      ('Record credit sales of goods', 'Record credit sales of services')]:
            steps.append(gateway('and', [{'steps': [activity(n)]} for n in names]))
    else:
        a, b = 'Run credit check', 'Perform approval review'
        steps = [activity('Record buyer details'), gateway('xor', [branch('Credit check only', activity(a)),
            branch('Approval review only', activity(b)), branch('Both credit check and approval review',
                gateway('and', [{'steps': [activity(a)]}, {'steps': [activity(b)]}]))]),
            activity('Send invoice through accounting software'), activity('Create physical invoice copy'),
            gateway('and', [{'steps': [activity('Record credit sales of goods')]},
                            {'steps': [activity('Record credit sales of services')]}])]
    return pair(case, '', steps)['plan']


def provider(value, status=200):
    sends = []
    def transport(request):
        sends.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status, json={'error': {'message': 'offline'}})
        return httpx.Response(200, json={'id': 'offline', 'object': 'chat.completion', 'created': 0,
            'model': 'qwen-plus', 'choices': [{'index': 0, 'finish_reason': 'stop',
                'message': {'role': 'assistant', 'content': json.dumps(value)}}]})
    p = PlanEvaluationProvider(prompt=runtime_plan_prompt(), api_key='offline',
        base_url='https://example.invalid/v1', model='qwen-plus', timeout_seconds=5,
        max_output_tokens=8192, max_retries=0, recovery_enabled=False,
        http_client=httpx.Client(transport=httpx.MockTransport(transport)))
    return p, sends


@pytest.mark.parametrize('case', ['inclusive-credit', 'parallel-receivables'])
def test_authored_receivables_reference_through_existing_api(monkeypatch, tmp_path, case):
    plan = reference(case)
    before = deepcopy(plan)
    p, sends = provider(plan)
    monkeypatch.setattr(main.generation_router, 'provider', p)
    monkeypatch.setattr(main.settings, 'auth_mode', 'legacy_local')
    monkeypatch.setattr(main.settings, 'process_library_db_path', str(tmp_path / 'library.sqlite3'))
    monkeypatch.setattr(main.recommendation_service, 'recommend', lambda *args, **kwargs: None)
    query = dict(CASES)[case]
    with TestClient(main.app, base_url='http://localhost') as client:
        response = client.post('/v1/generations', json={'query': query, 'explicit_user_action': True})
    assert response.status_code == 200
    result = response.json()
    assert result['status'] == 'generated', result
    graph = result['suggestion']['graph']
    assert result['suggestion']['editor_representation']['format'] == 'bpmn_xml'
    assert plan == before and len(sends) == 1
    assert sends[0]['messages'][1]['content'] == query
    assert result['suggestion']['provenance']['provider'] == 'qwen-plan-evaluation'
    if case == 'parallel-receivables':
        blocks = graph['blocks']
        assert len(blocks) == 3 and all(b['kind'] == 'and' for b in blocks)
        assert len({b[k] for b in blocks for k in ('entry_id', 'exit_id')}) == 6
    p.client.close()


@pytest.mark.parametrize('value,status,error', [
    ({'version': '1.0', 'status': 'unsupported', 'reason': 'Cross branch jump', 'limitations': ['jump']}, 200, 'unsupported_plan'),
    ({}, 200, 'invalid_plan_schema'),
    ({}, 429, 'provider_rate_limit'),
])
def test_plan_failure_never_calls_graph_fallback_or_repairs(value, status, error):
    p, sends = provider(value, status)
    result = GenerationRouter(p).route(GenerationRequest(query='Original query', explicit_user_action=True))
    assert result.error_code == error and len(sends) == 1
    assert result.suggestion is None and result.recovery is None
    p.client.close()


def test_factory_is_explicitly_gated_and_graph_fallback_unchanged(monkeypatch):
    monkeypatch.setattr(main.settings, 'generation_provider', 'qwen_plan')
    monkeypatch.setattr(main.settings, 'qwen_plan_experimental_enabled', False)
    assert main._configured_generation_provider() is None
    monkeypatch.setattr(main.settings, 'generation_api_key', 'offline')
    monkeypatch.setattr(main.settings, 'qwen_plan_experimental_enabled', True)
    monkeypatch.setattr(main.settings, 'qwen_structure_recovery_enabled', True)
    p = main._configured_generation_provider()
    assert isinstance(p, PlanEvaluationProvider) and not p.recovery_enabled
    assert p.client.max_retries == 0
    p.client.close()
    monkeypatch.setattr(main.settings, 'generation_provider', 'qwen')
    p = main._configured_generation_provider()
    assert not isinstance(p, PlanEvaluationProvider) and p.recovery_enabled
    p.client.close()
