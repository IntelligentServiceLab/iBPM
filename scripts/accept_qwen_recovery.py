"""Explicit three-case acceptance; six durable reservations maximum, never resumes calls."""
import argparse
import json
import os
from pathlib import Path

CASES = [
    ('inclusive-credit', "I need an accounts receivable workflow. First, record the buyer’s details. Depending on business needs, perform a credit check on the buying company, a post-credit-check approval review, or both. Then send the invoice through the accounting software and create a second physical copy. After the copy is complete, record credit sales of goods and credit sales of services in parallel. End the process after both records are completed."),
    ('parallel-receivables', "I need an accounts receivable workflow. First, record the buyer’s details and obtain approval for the post-credit-check review. Next, check the customer’s payment terms, generate the invoice, and send it through the accounting software in parallel. Once all three tasks are complete, arrange monthly contact with the customer and record the activity digitally at the same time. After both are finished, record credit sales of goods and services in parallel. End the process when both sales records are complete."),
    ('purchase-decision', "I need a purchase approval workflow. An employee submits a purchase request and the purchasing team checks the requested items and estimated cost. The manager then reviews the request. If approved, create a purchase order and notify the employee. If rejected, record the reason and notify the employee of the rejection. Close the request after the selected outcome is complete."),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--max-calls', type=int, default=0)
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps({'cases': CASES, 'maximum_calls': 6, 'executed': False}, ensure_ascii=True))
        return
    if args.max_calls != 6:
        raise SystemExit('This authorization is exactly three cases, at most six HTTP sends')
    from dotenv import load_dotenv
    load_dotenv(override=False)
    from app.core.config import Settings
    from app.schemas import GenerationRequest
    from app.services.generation import GenerationRouter
    from app.services.qwen_generation import QwenGenerationProvider, UpstreamBudgetExceeded
    settings = Settings()
    if not settings.generation_api_key:
        raise SystemExit('Qwen credential is unavailable; no request sent')
    args.output.mkdir(parents=True, exist_ok=False)
    count = 0
    summaries = []
    for case_id, query in CASES:
        directory = args.output / case_id
        directory.mkdir()
        (directory / 'request.json').write_text(json.dumps({'query': query}, ensure_ascii=False, indent=2), encoding='utf-8')
        def reserve(attempt):
            nonlocal count
            if count >= 6:
                raise UpstreamBudgetExceeded()
            with (args.output / 'reservations.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'case': case_id, 'ordinal': count + 1, 'attempt': attempt}) + '\n')
                stream.flush()
                os.fsync(stream.fileno())
            count += 1
        def observe(event, data):
            with (directory / 'events.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'event': event, 'data': data}, ensure_ascii=True) + '\n')
        provider = QwenGenerationProvider(api_key=settings.generation_api_key, base_url=settings.generation_endpoint,
            model=settings.generation_model, timeout_seconds=settings.generation_timeout_seconds,
            max_output_tokens=settings.generation_max_output_tokens, max_retries=0, recovery_enabled=True,
            before_attempt=reserve, observer=observe)
        response = GenerationRouter(provider=provider, observer=observe).route(GenerationRequest(query=query, explicit_user_action=True))
        (directory / 'response.json').write_text(response.model_dump_json(indent=2), encoding='utf-8')
        if response.status == 'generated':
            (directory / 'original.bpmn').write_text(response.suggestion.editor_representation.content, encoding='utf-8')
        summaries.append({'case': case_id, 'status': response.status, 'error_code': response.error_code,
                          'usage': response.usage.model_dump() if response.usage else None,
                          'recovery': response.recovery.model_dump() if response.recovery else None,
                          'semantic_review': 'pending', 'modeler': 'pending'})
        (args.output / 'summary.json').write_text(json.dumps({'cases': summaries, 'reserved_sends': count}, indent=2), encoding='utf-8')
        print(json.dumps({'case': case_id, 'status': response.status, 'error_code': response.error_code, 'reserved_sends': count}), flush=True)
    print('Completed fixed acceptance; no automatic repeat or extra cases.', flush=True)


if __name__ == '__main__':
    main()
