"""Request-local, bounded recovery for Qwen; shared validators remain authoritative."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import replace
import hashlib
import json
import logging
import time
import uuid

from app.schemas import GenerationRecoveryDiagnostics, GenerationResponse, GenerationUsage
from app.services.qwen_generation import QwenGenerationError
from app.services.plan_json import DuplicateJSONKeyError, parse_plan_json
from app.services.qwen_normalization import digest, normalize
from app.services.qwen_diagnostics import bounded_feedback, collect_structure_issues, DIAGNOSTICS_VERSION

LOG = logging.getLogger(__name__)
DEADLINE_SECONDS = 260


class Candidate:
    provider_name = 'qwen_candidate'

    def __init__(self, provider, suggestion):
        self.model_name = provider.model_name
        self.suggestion = suggestion

    def generate(self, request):
        return self.suggestion


def recover(router, request):
    started = time.monotonic()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='qwen-recovery')
    # The worker checks the shared absolute deadline before each send. A late response
    # is discarded and can never initiate another send after the caller times out.
    future = executor.submit(_run, router, request, started)
    try:
        return future.result(timeout=DEADLINE_SECONDS)
    except FutureTimeout:
        return GenerationResponse(query=request.query, status='generation_failed', error_code='generation_deadline',
                                  fallback_reason='Generation took too long. Your current canvas is unchanged.')
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def _run(router, request, started):
    provider = router.provider
    provider._deadline.set(started + DEADLINE_SECONDS)
    diagnostics = GenerationRecoveryDiagnostics(request_id=uuid.uuid4().hex)
    usages = []
    previous, issues = None, []
    response = None
    for attempt in range(2):
        remaining = DEADLINE_SECONDS - (time.monotonic() - started)
        if remaining <= 0:
            break
        diagnostics.correction_requested = attempt == 1
        diagnostics.upstream_calls += 1
        stage = 'provider'
        content = None
        try:
            content, statistics = provider.complete(request, previous=previous, issues=issues,
                                                     timeout=min(provider.timeout_seconds, remaining))
            usages.append(statistics)
            if time.monotonic() - started >= DEADLINE_SECONDS:
                break
            diagnostics.output_hashes.append(hashlib.sha256(content.encode()).hexdigest())
            stage = 'json'
            try:
                raw = parse_plan_json(content)
            except DuplicateJSONKeyError as exc:
                raise QwenGenerationError(exc.code, f'Duplicate JSON member at {exc.path[:256]}; current canvas preserved.') from None
            except ValueError:
                raise QwenGenerationError('invalid_model_json', 'The model returned invalid JSON.') from None
            try:
                normalized, rules = normalize(raw)
            except (TypeError, KeyError, ValueError):
                normalized, rules = raw, []
            diagnostics.normalized |= bool(rules)
            diagnostics.rules = sorted(set(diagnostics.rules + rules))
            diagnostics.normalized_hashes.append(digest(normalized))
            stage = 'schema'
            suggestion = provider.parse(json.dumps(normalized), statistics)
            stage = 'validation'
            conversion = {}
            def observe(event, data):
                if event == 'conversion_failed':
                    conversion.update(data)
                if router.observer:
                    router.observer(event, data)
            response = replace(router, provider=Candidate(provider, suggestion), observer=observe).route(request)
            if response.status == 'generated':
                diagnostics.final_stage = 'complete'
                diagnostics.error_code = None
                break
            code = response.error_code or 'invalid_provider_output'
            stage = 'conversion' if 'converted' in (response.fallback_reason or '') else 'validation'
            issues = [{'code': code, 'path': 'graph', 'rule': 'Complete graph validation and BPMN conversion must pass.'}]
            if conversion:
                issues[0]['path'] = conversion.get('path') or 'graph'
                issues[0]['rule'] = {
                    'invalid_block_gateways': 'Block kind and entry/exit gateway types must match; references must exist.',
                    'invalid_branch_conditions': 'AND exits have no conditions or defaults. XOR/OR non-default exits need conditions; default exits have none.',
                    'invalid_block_branches': 'Each split and its matching merge must connect at least two separate paths.',
                    'invalid_gateway_degree': 'Use separate split and merge gateways: split has one incoming, merge has one outgoing.',
                }.get(code, issues[0]['rule'])
            if response.suggestion:
                for validation in (response.suggestion.common_validation, response.suggestion.notation_validation):
                    if validation:
                        issues.extend({'code': issue.code, 'path': (issue.path or 'graph')[:160]} for issue in validation.issues[:10])
            independent = collect_structure_issues(suggestion.graph)
            # Detailed checks supplement, never override, the authoritative rejection.
            issues = bounded_feedback(independent + issues)
            provider._observe('structure_diagnostics', {'version': DIAGNOSTICS_VERSION,
                                                       'issues': issues, 'stage': stage})
        except QwenGenerationError as exc:
            stage = getattr(exc, 'stage', stage)
            if content is None:
                usages.append(getattr(exc, 'usage', None))
            code = exc.code
            response = GenerationResponse(query=request.query, status='generation_failed', error_code=code,
                                          fallback_reason=exc.safe_message)
            issues = [{'code': code, 'path': 'graph'}]
            issues.extend(getattr(exc, 'issues', []))
            issues = bounded_feedback(issues)
            provider._observe('structure_diagnostics', {'version': DIAGNOSTICS_VERSION,
                                                       'issues': issues, 'stage': stage})
            if not code.startswith(('invalid_model_', 'invalid_process_graph')) or content is None:
                diagnostics.final_stage, diagnostics.error_code = stage, code
                break
        except Exception as exc:  # noqa: BLE001 - never expose raw model output or exception text
            LOG.warning('Qwen recovery failed request_id=%s type=%s', diagnostics.request_id, type(exc).__name__)
            response = GenerationResponse(query=request.query, status='generation_failed', error_code='recovery_error',
                                          fallback_reason='The generated structure could not be processed. Your canvas is unchanged.')
            diagnostics.final_stage, diagnostics.error_code = stage, 'recovery_error'
            break
        diagnostics.final_stage, diagnostics.error_code = stage, code
        if content is None or len(content) > 200000:
            break
        previous = content
    if response is None or time.monotonic() - started >= DEADLINE_SECONDS:
        response = GenerationResponse(query=request.query, status='generation_failed', error_code='generation_deadline',
                                      fallback_reason='Generation took too long. Your current canvas is unchanged.')
        diagnostics.final_stage, diagnostics.error_code = 'deadline', 'generation_deadline'
    if response.status != 'generated' and diagnostics.final_stage == 'conversion':
        unsupported = (response.error_code or '').startswith('unsupported')
        response = response.model_copy(update={'fallback_reason':
            'This process uses a structure that is not supported yet.' if unsupported else
            'The generated process still has an invalid structure after validation. Your current canvas is unchanged.'})
    totals = {}
    for name in ('prompt_tokens', 'completion_tokens', 'total_tokens'):
        values = [getattr(usage, name, None) for usage in usages]
        totals[name] = sum(values) if values and all(value is not None for value in values) else None
    usage = GenerationUsage(**totals, latency_ms=round((time.monotonic() - started) * 1000))
    response = response.model_copy(update={'usage': usage, 'recovery': diagnostics})
    if response.suggestion:
        response = response.model_copy(update={'suggestion': response.suggestion.model_copy(update={'usage': usage})})
    LOG.info('Qwen recovery request_id=%s calls=%s rules=%s stage=%s code=%s hashes=%s',
             diagnostics.request_id, diagnostics.upstream_calls, diagnostics.rules, diagnostics.final_stage,
             diagnostics.error_code, diagnostics.output_hashes)
    provider._observe('recovery_result', {'diagnostics': diagnostics.model_dump(), 'response': response.model_dump()})
    return response
