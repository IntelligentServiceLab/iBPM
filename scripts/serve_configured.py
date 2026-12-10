"""Linux-friendly explicit-env launcher and offline check. No inference in check mode."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def load_environment(path):
    """Process environment wins; load selected file before legacy module imports."""
    from dotenv import load_dotenv
    env = Path(path).resolve()
    if not env.is_file():
        raise ValueError('Explicit environment file is missing')
    os.environ['FLOWSEEK_ENV_FILE'] = str(env)
    load_dotenv(env, override=False)
    return env


def offline_check(settings):
    from urllib.parse import urlsplit
    from app.services.llama_identity import load_identity
    checks = []
    def check(name, ok): checks.append({'name': name, 'status': 'passed' if ok else 'missing_or_invalid'})
    providers = [('embedding', settings.openai_api_key, settings.openai_base_url),
                 ('deepseek', settings.deepseek_api_key, settings.deepseek_base_url)]
    if settings.generation_provider in {'qwen', 'qwen_plan'}:
        providers.append(('qwen', settings.generation_api_key, settings.generation_endpoint))
    for label, key, endpoint in providers:
        check(label + '_credential_present', bool(key))
        try:
            u = urlsplit(endpoint or '')
            valid = (u.scheme in ['http', 'https'] and bool(u.hostname) and not u.username and not u.password
                     and not u.hostname.endswith('.example'))
        except ValueError: valid = False
        check(label + '_endpoint_configured', bool(valid))
    if settings.generation_provider == 'qwen_plan':
        check('qwen_plan_explicit_enable', settings.qwen_plan_experimental_enabled)
        check('qwen_model_configured', bool(settings.generation_model.strip()))
    identity = None
    if settings.generation_provider == 'llama_plan':
        check('llama_explicit_enable', settings.llama_plan_experimental_enabled)
        check('llama_identity_file_configured', bool(settings.llama_plan_identity_file))
        try:
            if not settings.llama_plan_identity_file: raise ValueError()
            identity = load_identity(settings.llama_plan_identity_file)
            check('llama_identity_valid', True)
        except (ValueError, OSError, TypeError): check('llama_identity_valid', False)
    for name, value in [('data', settings.flowseek_dataset_dir), ('cache', settings.flowseek_cache_dir),
                        ('logs', settings.llama_plan_audit_dir), ('library', settings.process_library_db_path)]:
        p = Path(value).resolve()
        if name == 'library': check('library_initialized', p.is_file())
        if name in ['data', 'cache'] and settings.flowseek_recommendation_enabled and not settings.flowseek_library_only:
            check(name + '_exists', p.is_dir())
    if settings.flowseek_library_only:
        check('library_only_session_and_index', settings.auth_mode == 'session' and settings.process_library_index_enabled)
    required = [r for r in checks if not r['name'].startswith(('qwen_', 'embedding_', 'deepseek_'))]
    if settings.flowseek_recommendation_enabled:
        required += [r for r in checks if r['name'].startswith(('embedding_', 'deepseek_'))]
    if settings.generation_provider in {'qwen', 'qwen_plan'}:
        required += [r for r in checks if r['name'].startswith('qwen_')]
    return {'status': 'passed' if all(r['status'] == 'passed' for r in required) else 'prerequisites_missing',
            'checks': checks, 'generation_provider': settings.generation_provider or 'disabled',
            'llama_identity': identity, 'llama_timeout_seconds': settings.llama_plan_timeout_seconds or settings.generation_timeout_seconds,
            'external_requests': 0, 'model_loaded': False, 'index_rebuilt': False,
            'remote_provider_connectivity': 'not_checked', 'secrets': 'presence only; never printed'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', type=Path, required=True)
    parser.add_argument('--service', choices=['check', 'backend', 'llama', 'worker'], default='check')
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    try:
        load_environment(args.env_file)
        from app.core.config import Settings
        settings = Settings(_env_file=args.env_file)
        result = offline_check(settings)
    except Exception as e:
        # ValidationError's formatted text may contain supplied values. Never dump it.
        print(json.dumps({'status': 'invalid_configuration', 'error_type': type(e).__name__,
                          'message': 'Check the selected env file; values and secrets are not printed.'}))
        return 2
    if args.service == 'check':
        print(json.dumps(result, ensure_ascii=False, indent=2)); return 0 if result['status'] == 'passed' else 2
    if result['status'] != 'passed':
        print(json.dumps(result, ensure_ascii=False, indent=2)); return 2
    if args.service == 'backend':
        import uvicorn
        uvicorn.run('app.main:app', host=settings.app_host, port=settings.app_port, access_log=False)
    elif args.service == 'worker':
        if not (settings.process_library_import_enabled and settings.process_library_upload_enabled and settings.process_library_index_enabled):
            raise SystemExit('Full worker requires upload, ZIP import and indexing to be enabled')
        for name in ('LLAMA3_BASE_MODEL_PATH', 'LLAMA3_LORA_PATH'):
            if not os.getenv(name) or not Path(os.environ[name]).is_dir():
                raise SystemExit(f'Full worker requires a local model directory in {name}')
        os.environ['FLOWSEEK_REQUIRE_GPU'] = '1'
        from scripts import run_import_worker
        sys.argv = ['run_import_worker', '--database', settings.process_library_db_path, '--pipeline']
        return run_import_worker.main()
    else:
        required = ['LLAMA_BASE_MODEL_PATH', 'LLAMA_ADAPTER_PATH', 'LLAMA_MODEL_MANIFEST', 'LLAMA_PLAN_PROMPT_FILE']
        if not all(os.getenv(n) for n in required) or not settings.llama_plan_identity_file:
            raise SystemExit('Configure all external Llama asset paths and identity; no implicit Adapter selection')
        from scripts import serve_llama_plan
        old = sys.argv
        sys.argv = ['serve_llama_plan', '--model', os.environ['LLAMA_BASE_MODEL_PATH'],
            '--adapter', os.environ['LLAMA_ADAPTER_PATH'], '--model-manifest', os.environ['LLAMA_MODEL_MANIFEST'],
            '--prompt', os.environ['LLAMA_PLAN_PROMPT_FILE'], '--identity-file', settings.llama_plan_identity_file,
            '--audit-dir', str(Path(settings.llama_plan_audit_dir).parent / 'model'),
            '--port', os.getenv('LLAMA_MODEL_PORT', '8011'), '--generation-timeout', os.getenv('LLAMA_MODEL_TIMEOUT_SECONDS', '110'),
            '--retention-days', str(settings.llama_plan_debug_retention_days)]
        if settings.llama_plan_debug_content: sys.argv.append('--debug-content')
        try: serve_llama_plan.main()
        finally: sys.argv = old
    return 0


if __name__ == '__main__': raise SystemExit(main())
