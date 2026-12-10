"""Single-model, single-inference localhost service. No training or output repair."""
import argparse
import hashlib
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app.services.generation_audit import GenerationAudit, IDENTITY
from app.services.llama_identity import load_identity
from scripts.run_stage7_llama import digest, verify_model


class ContextLimit(ValueError):
    pass


class ModelRunner:
    def __init__(self, args):
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
        expected = load_identity(args.identity_file)
        if digest(args.adapter / 'adapter_model.safetensors') != expected['adapter_sha256']:
            raise RuntimeError('Adapter does not match the configured identity manifest')
        if digest(args.prompt) != expected['prompt_sha256']:
            raise RuntimeError('Pinned prompt does not match')
        manifest = verify_model(args.model, args.model_manifest)
        files_sha = hashlib.sha256(json.dumps(manifest['files'], sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        if files_sha != expected['model_files_sha256']:
            raise RuntimeError('Pinned ModelScope files do not match')
        if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
            raise RuntimeError('Expose exactly one CUDA GPU')
        self.identity = expected
        self.prompt = args.prompt.read_text(encoding='utf-8')
        self.tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
        self.model = AutoModelForCausalLM.from_pretrained(args.model, local_files_only=True,
            device_map={'': 0}, dtype=torch.bfloat16, attn_implementation='sdpa',
            quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
                bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.bfloat16))
        self.model = PeftModel.from_pretrained(self.model, args.adapter, is_trainable=False)
        self.model.eval()
        self.timeout = args.generation_timeout

    def generate(self, query, max_output_tokens):
        import torch
        from transformers import StoppingCriteria
        prefix = self.tokenizer.apply_chat_template(
            [{'role': 'system', 'content': self.prompt}, {'role': 'user', 'content': query}],
            tokenize=False, add_generation_prompt=True, date_string='21 Oct 2026')
        ids = self.tokenizer(prefix, add_special_tokens=False, return_tensors='pt').to('cuda')
        context = int(self.model.config.max_position_embeddings)
        if ids['input_ids'].shape[1] + max_output_tokens > context:
            raise ContextLimit('Context budget exceeded; no input truncation')
        started = time.monotonic()
        deadline = started + self.timeout
        class Stop(StoppingCriteria):
            def __call__(self, input_ids, scores, **kwargs):
                return time.monotonic() >= deadline
        eos = list({self.tokenizer.eos_token_id, self.tokenizer.convert_tokens_to_ids('<|eot_id|>')})
        torch.manual_seed(42)
        with torch.inference_mode():
            result = self.model.generate(**ids, do_sample=False, max_new_tokens=max_output_tokens,
                eos_token_id=eos, pad_token_id=self.tokenizer.eos_token_id,
                use_cache=True, stopping_criteria=[Stop()])
        torch.cuda.synchronize()
        tokens = result[0, ids['input_ids'].shape[1]:].tolist()
        reason = 'stop' if tokens and tokens[-1] in eos else ('timeout' if time.monotonic() >= deadline else 'length')
        count = int(ids['input_ids'].shape[1])
        return {'raw_output': self.tokenizer.decode(tokens, skip_special_tokens=True),
                'finish_reason': reason, 'identity': self.identity,
                'usage': {'prompt_tokens': count, 'completion_tokens': len(tokens),
                          'total_tokens': count + len(tokens), 'latency_ms': round((time.monotonic() - started) * 1000)}}


def make_handler(runner, audit, api_key=None):
    lock = threading.Lock()
    seen = set()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # No URL/body/headers in default HTTP access logs.

        def reply(self, status, payload):
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            if self.path == '/health':
                self.reply(200, {'status': 'ready', 'identity': runner.identity})
            else:
                self.reply(404, {'error_code': 'not_found'})

        def do_POST(self):
            if self.path != '/v1/generation-plans':
                self.reply(404, {'error_code': 'not_found'}); return
            if api_key and not secrets.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + api_key):
                self.reply(401, {'error_code': 'authentication_failed'}); return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 64000:
                    self.reply(413, {'error_code': 'request_too_large'}); return
                self.connection.settimeout(130)
                payload = json.loads(self.rfile.read(length))
                query, request_id, budget = payload['query'], payload['request_id'], payload.get('max_output_tokens', 1536)
                if (not isinstance(query, str) or not 0 < len(query) <= 4000
                        or not isinstance(request_id, str) or not IDENTITY.fullmatch(request_id)
                        or type(budget) is not int or not 256 <= budget <= 32768):
                    raise ValueError('Invalid request')
            except (ValueError, TypeError, KeyError, TimeoutError):
                self.reply(400, {'error_code': 'invalid_request'}); return
            if not lock.acquire(blocking=False):
                self.reply(429, {'error_code': 'model_busy'}); return
            try:
                if request_id in seen:
                    self.reply(409, {'error_code': 'duplicate_request_not_regenerated'}); return
                if len(seen) >= 10000:
                    self.reply(503, {'error_code': 'session_request_limit'}); return
                seen.add(request_id)
                audit.cleanup()
                audit.event(request_id=request_id, stage='inference', status='started', max_output_tokens=budget,
                            **runner.identity)
                audit.content(request_id, 'request.json', {'query': query, 'max_output_tokens': budget})
                result = runner.generate(query, budget)
                result['request_id'] = request_id
                audit.content(request_id, 'raw.txt', result['raw_output'])
                audit.content(request_id, 'model-response.json', result)
                audit.event(request_id=request_id, model=runner.identity['model'], stage='inference',
                    status=result['finish_reason'], max_output_tokens=budget, **result['usage'])
                self.reply(200, result)
            except ContextLimit:
                audit.event(request_id=request_id, model=runner.identity['model'], stage='inference', status='failed', error_code='context_limit')
                self.reply(413, {'error_code': 'context_limit'})
            except Exception:
                audit.event(request_id=request_id, model=runner.identity['model'], stage='inference', status='failed', error_code='inference_failed')
                self.reply(500, {'error_code': 'inference_failed'})
            finally:
                lock.release()
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('model', 'adapter', 'prompt', 'model-manifest', 'audit-dir'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--port', type=int, default=8011)
    parser.add_argument('--generation-timeout', type=int, default=110)
    parser.add_argument('--debug-content', action='store_true')
    parser.add_argument('--retention-days', type=int, default=7)
    parser.add_argument('--identity-file', type=Path)
    args = parser.parse_args()
    audit = GenerationAudit(args.audit_dir, debug_content=args.debug_content, retention_days=args.retention_days)
    runner = ModelRunner(args)
    server = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler(runner, audit, os.getenv('LLAMA_PLAN_API_KEY')))
    print(json.dumps({'status': 'ready', 'model': runner.identity['model'], 'port': args.port, 'training': False}), flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
