"""Offline local Llama baseline, length inspection and explicitly gated 20-step smoke."""
import argparse
import hashlib
import importlib.metadata
import json
import time
import traceback
from pathlib import Path


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def verify_model(model, record):
    data = json.loads(record.read_text(encoding='utf-8'))
    files = data['files']
    required = {'config.json', 'tokenizer.json', 'tokenizer_config.json',
                'model.safetensors.index.json'}
    index = json.loads((model/'model.safetensors.index.json').read_text())
    required.update(index['weight_map'].values())
    assert required <= files.keys(), 'Fingerprint record lacks required files'
    for name, item in files.items():
        assert Path(name).name == name, 'Invalid fingerprint path'
        assert digest(model/name) == item['sha256'], f'Model bytes changed: {name}'
    return data


def messages(prompt, text):
    return [{'role': 'system', 'content': prompt}, {'role': 'user', 'content': text}]


def encode_training(tokenizer, prompt, row):
    chat = messages(prompt, row['input'])
    prefix = tokenizer.apply_chat_template(chat, tokenize=False, add_generation_prompt=True,
                                          date_string='21 Oct 2026')
    full = tokenizer.apply_chat_template(chat + [{'role': 'assistant',
        'content': json.dumps(row['plan'], ensure_ascii=False, separators=(',', ':'))}],
        tokenize=False, add_generation_prompt=False, date_string='21 Oct 2026')
    assert full.startswith(prefix), 'Template text prefix mismatch; do not train'
    encoded = tokenizer(full, add_special_tokens=False, return_offsets_mapping=True)
    ids = encoded['input_ids']
    # Tokenize once: BPE can merge prompt-ending whitespace with response text.
    # A boundary-spanning token is supervised when it contains response characters.
    labels = [token if end > len(prefix) else -100
              for token, (start, end) in zip(ids, encoded['offset_mapping'], strict=True)]
    for start, end in encoded['offset_mapping']:
        if start < len(prefix) < end:
            assert full[start:len(prefix)].isspace(), 'Boundary token contains non-whitespace prompt text'
    assert any(label != -100 for label in labels), 'No assistant target tokens'
    return {'input_ids': ids, 'attention_mask': encoded['attention_mask'], 'labels': labels}


def approved_rows(rows, approvals):
    confirmed = {r['source_path']: r for r in approvals}
    selected = [r for r in rows if r['priority_smoke_candidate']]
    assert len(selected) == 16, 'Exactly 16 priority samples required'
    for r in selected:
        a = confirmed.get(r['source_path'], {})
        assert a.get('source_sha256') == r['source_sha256'], 'Approval source mismatch'
        if a.get('user_controlled_experiment_decision') is True:
            assert a.get('scope') == '16_samples_20_optimizer_steps', 'Wrong experiment scope'
            assert a.get('decision_evidence'), 'User decision evidence required'
            continue
        assert a.get('owner_confirmed') is True, 'Owner approval required'
        assert a.get('license_confirmed') is True, 'Training permission required'
        assert a.get('owner_evidence') and a.get('license_evidence'), 'Evidence required'
    return selected


def main(args):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    args.output.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    report = {'mode': args.mode, 'status': 'started', 'model': str(args.model),
              'runner_sha256':digest(__file__),
              'input_sha256': digest(args.input), 'prompt_sha256': digest(args.prompt),
              'model_manifest_sha256': digest(args.model_manifest), 'packages': {}}
    try:
        report['model_fingerprint'] = verify_model(args.model, args.model_manifest)
        for package in ('torch', 'transformers', 'peft', 'bitsandbytes', 'accelerate'):
            report['packages'][package] = importlib.metadata.version(package)
        prompt = args.prompt.read_text(encoding='utf-8')
        rows = json.loads(args.input.read_text(encoding='utf-8'))
        tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
        report['chat_template_sha256'] = hashlib.sha256(tokenizer.chat_template.encode()).hexdigest()
        report['date_string'] = '21 Oct 2026'
        (args.output/'prompt.txt').write_text(prompt, encoding='utf-8')
        (args.output/'input.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
        (args.output/'chat_template.jinja').write_text(tokenizer.chat_template, encoding='utf-8')
        if args.mode == 'lengths':
            lengths = [{'id': r['source_path'], 'tokens': len(encode_training(tokenizer, prompt, r)['input_ids'])}
                       for r in rows]
            report.update(status='passed', lengths=lengths,
                          over_4096=[r['id'] for r in lengths if r['tokens'] > 4096])
            return
        if args.mode == 'baseline':
            assert args.evaluation_use_confirmed, 'Confirm source/model evaluation use before execution'
            assert len(rows) == 12 and all(r['split'] == 'validation' for r in rows)
            assert all(r.get('family') for r in rows)
            if args.adapter:
                report['adapter_files'] = {p.name:digest(p) for p in args.adapter.iterdir() if p.is_file()}
        else:
            assert args.execute_training and args.approvals, 'Training execution and approvals required'
            rows = approved_rows(rows, json.loads(args.approvals.read_text(encoding='utf-8')))
            report['approval_sha256'] = digest(args.approvals)
        assert torch.cuda.is_available() and torch.cuda.device_count() == 1
        report['gpu'] = torch.cuda.get_device_name(0)
        torch.manual_seed(42)
        torch.cuda.reset_peak_memory_stats()
        model = AutoModelForCausalLM.from_pretrained(args.model, local_files_only=True,
            device_map={'': 0}, dtype=torch.bfloat16, attn_implementation='sdpa',
            quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4',
                bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=torch.bfloat16))
        eos = list({tokenizer.eos_token_id, tokenizer.convert_tokens_to_ids('<|eot_id|>')})
        if args.mode == 'baseline':
            if args.adapter:
                from peft import PeftModel
                model = PeftModel.from_pretrained(model, args.adapter, is_trainable=False)
            model.eval()
            results = []
            from scripts.evaluate_stage7_saved import evaluate
            for i, row in enumerate(rows):
                print(f'Inference {i+1}/12: {row["id"]}', flush=True)
                prefix = tokenizer.apply_chat_template(messages(prompt, row['requirement']),
                    tokenize=False, add_generation_prompt=True, date_string='21 Oct 2026')
                prefix = tokenizer(prefix, add_special_tokens=False)['input_ids']
                assert len(prefix)+4096 <= model.config.max_position_embeddings
                ids = torch.tensor([prefix], device='cuda')
                attempt = args.output/f'{i:02d}'
                attempt.mkdir()
                (attempt/'started.json').write_text(json.dumps({'id':row['id']}))
                torch.cuda.synchronize()
                t = time.perf_counter()
                try:
                    with torch.inference_mode():
                        output = model.generate(input_ids=ids, attention_mask=torch.ones_like(ids),
                            do_sample=False, max_new_tokens=4096, eos_token_id=eos,
                            pad_token_id=tokenizer.eos_token_id, use_cache=True)
                    torch.cuda.synchronize()
                    tokens = output[0, len(prefix):].tolist()
                    raw = tokenizer.decode(tokens, skip_special_tokens=True)
                    (attempt/'raw.txt').write_text(raw, encoding='utf-8')
                    try:
                        parsed = json.loads(raw)
                        (attempt/'parsed.json').write_text(json.dumps(parsed, indent=2), encoding='utf-8')
                    except json.JSONDecodeError:
                        pass
                    result = {'id':row['id'], 'input_tokens':len(prefix), 'output_tokens':len(tokens),
                              'elapsed_seconds':time.perf_counter()-t, 'technical':evaluate(raw),
                              'semantic_review':'pending_activity_and_order_review',
                              'hit_length_limit':len(tokens) == 4096 and tokens[-1] not in eos}
                except Exception:  # noqa: BLE001 - retain per-attempt error, never retry
                    result = {'id':row['id'], 'error':traceback.format_exc()}
                (attempt/'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
                results.append(result)
            report.update(status='completed', attempted=len(results), results=results,
                          scope='validation sequence only; not independent test',
                          generation={'do_sample':False,'max_new_tokens':4096,'eos_token_id':eos,
                                      'repair':False,'examples':[],'retry':False})
            report['stage_counts'] = {stage:sum(r.get('technical', {}).get(stage) == 'passed' for r in results)
                                      for stage in ('json','fields','expansion','graph','bpmn')}
            return
        from peft import LoraConfig, PeftModel, get_peft_model, prepare_model_for_kbit_training
        from transformers import Trainer, TrainingArguments, default_data_collator
        encoded = [encode_training(tokenizer, prompt, r) for r in rows]
        assert all(len(r['input_ids']) <= 4096 for r in encoded), 'Overlength: no silent truncation'
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True,
                            gradient_checkpointing_kwargs={'use_reentrant':False})
        model = get_peft_model(model, LoraConfig(r=16, lora_alpha=32, lora_dropout=.05,
                                               target_modules='all-linear', task_type='CAUSAL_LM'))
        model.config.use_cache = False
        initial_adapters = {n:p.detach().cpu().clone() for n,p in model.named_parameters() if p.requires_grad}
        class Samples(torch.utils.data.Dataset):
            def __len__(self):
                return len(encoded)
            def __getitem__(self, i):
                return encoded[i]
        train_args = TrainingArguments(output_dir=str(args.output/'checkpoints'), max_steps=20,
            per_device_train_batch_size=1, gradient_accumulation_steps=8, learning_rate=1e-4,
            bf16=True, gradient_checkpointing=True,
            gradient_checkpointing_kwargs={'use_reentrant':False}, save_steps=10,
            save_total_limit=3, logging_steps=1, report_to='none', seed=42, data_seed=42,
            optim='adamw_torch', remove_unused_columns=False)
        trainer = Trainer(model=model, args=train_args, train_dataset=Samples(),
                          data_collator=default_data_collator)
        if args.resume:
            assert (args.resume/'trainer_state.json').is_file()
            assert (args.resume/'optimizer.pt').is_file(), 'Optimizer checkpoint missing'
        trainer.train(resume_from_checkpoint=str(args.resume) if args.resume else None)
        assert trainer.state.global_step == 20
        changed = [n for n,p in model.named_parameters() if n in initial_adapters
                   and not torch.equal(p.detach().cpu(), initial_adapters[n])]
        assert changed, 'No adapter parameter changed'
        trainer.save_model(str(args.output/'adapter'))
        tokenizer.save_pretrained(args.output/'adapter')
        report.update(status='trained', optimizer_steps=trainer.state.global_step,
                      train_args=train_args.to_dict(), training_lengths=[len(r['input_ids']) for r in encoded],
                      changed_adapter_tensors=len(changed), loss_log=trainer.state.log_history,
                      supervision='assistant response and end-of-turn; prompt masked; boundary whitespace checked',
                      training_sample_ids=[r['source_path'] for r in rows])
        report['adapter_files'] = {p.name:digest(p) for p in (args.output/'adapter').iterdir() if p.is_file()}
        # Explicitly reload saved adapter on the same quantized base and test local inference.
        base = model.unload()
        reloaded = PeftModel.from_pretrained(base, args.output/'adapter', is_trainable=False)
        reloaded.eval()
        with torch.inference_mode():
            reloaded.generate(input_ids=torch.tensor([encoded[0]['input_ids'][:16]], device='cuda'),
                              max_new_tokens=8, do_sample=False, pad_token_id=tokenizer.eos_token_id)
        report['adapter_reload_inference'] = 'passed_synthetic_prefix_not_quality_metric'
        report['resume_executed'] = bool(args.resume)
    except Exception:
        report.update(status='failed', error=traceback.format_exc())
        raise
    finally:
        report['elapsed_seconds'] = time.perf_counter()-started
        if torch.cuda.is_available():
            report['peak_allocated_GiB'] = torch.cuda.max_memory_allocated()/2**30
            report['peak_reserved_GiB'] = torch.cuda.max_memory_reserved()/2**30
        (args.output/'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({k:report.get(k) for k in ('status','stage_counts','elapsed_seconds')}, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['baseline','lengths','train'], required=True)
    for name in ('model','model-manifest','input','prompt','output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--evaluation-use-confirmed', action='store_true')
    parser.add_argument('--execute-training', action='store_true')
    parser.add_argument('--approvals', type=Path)
    parser.add_argument('--resume', type=Path)
    parser.add_argument('--adapter', type=Path)
    main(parser.parse_args())
