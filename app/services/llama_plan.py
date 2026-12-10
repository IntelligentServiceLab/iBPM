"""Experimental Llama boundary with default-off bounded repair; no model retries."""
from __future__ import annotations

import json
import time
from contextvars import ContextVar
from uuid import uuid4

import httpx
from pydantic import ValidationError

from app.schemas import GenerationProvenance, GenerationSuggestion, GenerationUsage
from app.services.qwen_generation import QwenGenerationError
from app.services.plan_json import DuplicateJSONKeyError, parse_plan_json
from app.services.generation_audit import GenerationAudit
from app.services.llama_identity import ADAPTER_SHA, PROMPT_SHA, MODEL_FILES_SHA, MODEL_NAME, DEFAULT_IDENTITY
from evaluation.generation.plan_expander import ExpansionError, expand_plan
from evaluation.generation.plan_types import DRAFT_ADAPTER, Plan



def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError('Ambiguous duplicate JSON key')
        value[key] = item
    return value


class LlamaPlanProvider:
    provider_name = 'llama_plan_experimental'
    model_name = MODEL_NAME

    def __init__(self, *, endpoint: str, timeout_seconds=120, api_key=None,
                 audit_dir='output/llama-workbench/provider', http_client=None,
                 max_output_tokens=1536, debug_content=False, retention_days=7, expected_identity=None,
                 json_closer_repair_enabled=False, explicit_lane_repair_enabled=False):
        self.identity = dict(expected_identity or DEFAULT_IDENTITY)
        self.model_name = self.identity['model']
        self.endpoint = endpoint.rstrip('/')
        self.api_key = api_key
        self.timeout = timeout_seconds
        if not 256 <= max_output_tokens <= 32768:
            raise ValueError('Invalid output token budget')
        self.max_output_tokens = max_output_tokens
        if type(json_closer_repair_enabled) is not bool or type(explicit_lane_repair_enabled) is not bool:
            raise ValueError('Repair switches must be explicit booleans')
        self.json_closer_repair_enabled = json_closer_repair_enabled
        self.explicit_lane_repair_enabled = explicit_lane_repair_enabled
        self.audit = GenerationAudit(audit_dir, debug_content=debug_content, retention_days=retention_days)
        self.client = http_client or httpx.Client(timeout=timeout_seconds, follow_redirects=False,
                                                transport=httpx.HTTPTransport(retries=0))
        self._case = ContextVar('llama_case', default=None)

    def _save(self, name, value):
        case = self._case.get()
        if case:
            self.audit.content(case['request_id'], name, value)

    def _try_repair(self, raw, query):
        if not (self.json_closer_repair_enabled or self.explicit_lane_repair_enabled):
            return None
        try:
            from app.services.bounded_plan_repair import attempt_repair, RepairPolicy
            result = attempt_repair(raw, query, parse=parse_plan_json,
                policy=RepairPolicy(self.json_closer_repair_enabled, self.explicit_lane_repair_enabled))
        except Exception as exc:
            self.audit.event(request_id=self._case.get()['request_id'], model=self.model_name, stage='bounded_repair',
                status='rejected', repair_reason='policy_failure', original_error_code=type(exc).__name__)
            return None
        self._save('repair-attempt.json', result.evidence())
        self.audit.event(request_id=self._case.get()['request_id'], model=self.model_name, stage='bounded_repair',
            status=result.status, repair_type=result.rule, repair_reason=result.reason,
            original_error_code=result.original_error, raw_output_sha256=result.raw_sha256,
            repaired_plan_sha256=result.repaired_sha256, repair_candidate_count=result.candidate_count,
            repair_policy='bounded-plan-repair-1')
        if result.status != 'applied': return None
        self._case.get()['repair'] = result.evidence()
        self._save('repaired-plan.json', result.payload)
        return result.payload

    def record_response(self, response):
        state = self._case.get()
        if not state:
            return response
        if response.status == 'generated' and 'narrative' in type(response).model_fields:
            note = 'Experimental Llama output: technical validation is not business-semantic approval. Review activities and control flow.'
            if state.get('complex'):
                note += ' Complex flow: verify conditions/defaults, repeats, subprocess scope and role assignments.'
            if state.get('unresolved'):
                note += ' Clarification required: unresolved work is not a completed business flow.'
            if state.get('repair'):
                note += ' Bounded technical repair applied: ' + state['repair']['rule'] + '; original output retained under the configured audit policy.'
            response = response.model_copy(update={'narrative': note})
        self.audit.event(request_id=state['request_id'], model=self.model_name, stage='workbench',
            status=response.status, error_code=getattr(response, 'error_code', None),
            latency_ms=round((time.monotonic() - state['started']) * 1000))
        self._save('workbench-response.json', response.model_dump(mode='json'))
        self._case.set(None)
        return response

    def generate(self, request):
        self.audit.cleanup()
        request_id = uuid4().hex
        self._case.set({'request_id': request_id, 'started': time.monotonic()})
        self.audit.event(request_id=request_id, model=self.model_name, stage='request', status='started',
                         max_output_tokens=self.max_output_tokens,
                         **{k: v for k, v in self.identity.items() if k != 'model'})
        self._save('request.json', request.model_dump(mode='json'))
        try:
            return self._generate(request, request_id)
        except QwenGenerationError as exc:
            self.audit.event(request_id=request_id, model=self.model_name, stage='provider',
                             status='failed', error_code=exc.code)
            raise

    def _generate(self, request, request_id):
        if not request.explicit_user_action:
            raise QwenGenerationError('explicit_action_required', '请明确点击生成后再调用模型。')
        if request.intent == 'modify' or request.draft is not None:
            raise QwenGenerationError('llama_modify_not_enabled', '实验模型暂不执行画布的自动语义改写；请在画布中手工编辑，或切换已配置的Qwen。')
        if request.target_notation not in ('auto', 'bpmn'):
            raise QwenGenerationError('notation_mismatch', 'Llama实验入口目前仅生成BPMN。')
        started = time.monotonic()
        headers = {'Authorization': f'Bearer {self.api_key}'} if self.api_key else {}
        try:
            response = self.client.post(self.endpoint + '/v1/generation-plans',
                json={'query': request.query, 'request_id': request_id, 'max_output_tokens': self.max_output_tokens},
                headers=headers, timeout=self.timeout)
        except httpx.TimeoutException:
            raise QwenGenerationError('provider_timeout', '模型请求超时；原画布未替换，不自动重试。') from None
        except httpx.HTTPError:
            raise QwenGenerationError('provider_connection', '无法连接Llama模型服务，原画布未替换。') from None
        if response.status_code == 429 or response.status_code == 503:
            raise QwenGenerationError('provider_rate_limit', '模型正在处理其他请求，请稍后手动发起。')
        if response.status_code in (401, 403):
            raise QwenGenerationError('provider_authentication', 'Llama服务认证未通过。')
        if response.status_code == 413:
            raise QwenGenerationError('provider_context_limit', '输入和输出预算超过模型上下文；未自动截断。')
        if response.status_code != 200 or len(response.content) > 2_000_000:
            raise QwenGenerationError('provider_service_error', 'Llama模型服务返回异常，原画布未替换。')
        try:
            # The envelope is transport data, but raw_output and identity must
            # also be unambiguous before trusting any selected model payload.
            data = parse_plan_json(response.content)
            identity = data['identity']
            if data['request_id'] != request_id or any(identity[k] != v for k, v in self.identity.items()):
                raise ValueError('Identity mismatch')
            raw = data['raw_output']
            if not isinstance(raw, str) or not 0 < len(raw) <= 1_000_000:
                raise ValueError('Invalid output')
        except DuplicateJSONKeyError as exc:
            self._save('rejected-envelope.json', {'code': 'duplicate_response_key', 'path': exc.path})
            raise QwenGenerationError('llama_identity_or_output_invalid',
                f'Duplicate response envelope member at {exc.path[:256]}; current canvas preserved.') from None
        except (ValueError, TypeError, KeyError, AssertionError):
            self._save('rejected-envelope.json', data if 'data' in locals() else {'invalid_envelope': True})
            raise QwenGenerationError('llama_identity_or_output_invalid', '模型身份不符或响应未完整结束；原画布未替换。') from None
        self._save('raw.txt', raw)
        self._save('model-response.json', data)
        if data.get('finish_reason') != 'stop':
            raise QwenGenerationError('provider_truncated', '模型未完整结束，未拼接、补全或自动重试；原画布保留。')
        try:
            payload = parse_plan_json(raw)
        except DuplicateJSONKeyError as exc:
            self._save('json-failure.json', {'code': exc.code, 'path': exc.path})
            raise QwenGenerationError(exc.code, f'Duplicate JSON member at {exc.path[:256]}; current canvas preserved.') from None
        except (ValueError, TypeError, RecursionError):
            payload = self._try_repair(raw, request.query) if self.json_closer_repair_enabled else None
            if payload is None:
                raise QwenGenerationError('invalid_model_json', '模型输出不是合法JSON，未找到安全的受限修复；原画布保留。') from None
        else:
            self._save('parsed.json', payload)
        try:
            parsed = DRAFT_ADAPTER.validate_python(payload)
        except ValidationError:
            raise QwenGenerationError('invalid_plan_schema', '模型输出不符合GenerationPlan契约，原画布未替换。') from None
        if not isinstance(parsed, Plan):
            raise QwenGenerationError('unsupported_plan', '模型报告该需求含不支持的控制流；请保留原图并人工处理。')
        def contains(value, kinds):
            if isinstance(value, dict):
                return value.get('type') in kinds or any(contains(v, kinds) for v in value.values())
            return isinstance(value, list) and any(contains(v, kinds) for v in value)
        self._case.get().update(complex=bool(parsed.lanes) or contains(payload, {'or', 'loop', 'subprocess'}),
                                 unresolved=contains(payload, {'unresolved'}))
        try:
            graph = expand_plan(payload)
        except ExpansionError as exc:
            self._save('expansion-failure.json', {'code': exc.code, 'path': exc.path})
            repaired = (self._try_repair(raw, request.query)
                        if exc.code == 'invalid_plan_lane' and self.explicit_lane_repair_enabled else None)
            if repaired is None:
                raise QwenGenerationError('invalid_plan_expansion', '模型结构无法确定性展开，原画布未替换。') from None
            payload = repaired
            graph = expand_plan(payload)
            self._case.get()['complex'] = bool(payload['lanes']) or contains(payload, {'or', 'loop', 'subprocess'})
        graph.metadata.provenance.update({'experimental': True, 'requires_semantic_review': True,
            'contains_complex_structure': self._case.get()['complex'],
            'requires_clarification': self._case.get()['unresolved']})
        repair = self._case.get().get('repair')
        if repair:
            graph.metadata.provenance.update({'bounded_repair_applied': True, 'bounded_repair_type': repair['rule'],
                'bounded_repair_policy': 'bounded-plan-repair-1', 'raw_output_sha256': repair['raw_sha256'],
                'delivered_plan_sha256': repair['repaired_sha256']})
        self._save('graph.json', graph.model_dump(mode='json'))
        usage = data.get('usage', {})
        def count(name):
            val = usage.get(name)
            return val if type(val) is int and val >= 0 else None
        self.audit.event(request_id=request_id, model=self.model_name, stage='expanded', status='passed',
            prompt_tokens=count('prompt_tokens'), completion_tokens=count('completion_tokens'),
            total_tokens=count('total_tokens'), latency_ms=round((time.monotonic() - started) * 1000))
        return GenerationSuggestion(format='process_graph_json', graph=graph, target_notation='bpmn',
            provenance=GenerationProvenance(provider=self.provider_name, model=self.model_name),
            usage=GenerationUsage(prompt_tokens=count('prompt_tokens'), completion_tokens=count('completion_tokens'),
                total_tokens=count('total_tokens'), latency_ms=round((time.monotonic() - started) * 1000)))
