"""Versioned SFT training proposal runner; explicit execution required, no downloads."""
import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import time
from pathlib import Path

from scripts.run_stage7_llama import digest, encode_training, verify_model


def main(args):
    config=json.loads(args.config.read_text(encoding='utf-8'))
    train=[json.loads(s) for s in args.train.read_text(encoding='utf-8').splitlines()]
    validation=[json.loads(s) for s in args.validation.read_text(encoding='utf-8').splitlines()]
    assert digest(args.train)==config['train_sha256']
    assert digest(args.validation)==config['validation_sha256']
    assert len(train)==config['train_samples'] and len(validation)==config['validation_samples']
    assert not {r['family'] for r in train}&{r['family'] for r in validation}
    assert all(r['split']=='train' for r in train)
    assert all(r['split']=='validation' for r in validation)
    assert config['micro_batch'] == 1 and config['gradient_accumulation'] == 16
    assert config['epochs'] == 2
    steps = math.ceil(len(train) / config['gradient_accumulation']) * config['epochs']
    assert steps == config['planned_optimizer_steps']
    if config['data_version'] == 'sft-v1.2':
        assert len(train) == 1536 and steps == 192
    else:
        assert config['data_version'] == 'sft-v2-draft1'
        assert len(train) == 1920 and steps == 240
    if not args.execute_training:
        print(json.dumps({'status':'dry_run','train':len(train),'validation':len(validation),
                          'epochs':2,'planned_optimizer_steps':math.ceil(len(train)/16)*2,
                          'training_started':False},indent=2))
        return
    if config['data_version'] != 'sft-v1.2':
        assert config.get('execution_authorized') is True, 'SFT v2 preparation only; explicit user approval still required'
        assert args.initial_adapter and digest(args.initial_adapter/'adapter_model.safetensors') == config['initial_adapter_sha256']
    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import (
        AutoModelForCausalLM,
        AutoTokenizer,
        BitsAndBytesConfig,
        Trainer,
        TrainerCallback,
        TrainingArguments,
        default_data_collator,
    )
    args.output.mkdir(parents=True,exist_ok=False)
    started=time.perf_counter()
    deadline=float(os.environ['FLOWSEEK_GPU_DEADLINE'])
    assert time.time() < deadline - 180, 'Insufficient shared budget'
    record={'config':config,'status':'started','packages':{},'seed':42,
            'initialization':('Adapter weights only, new optimizer and scheduler; not optimizer-state resume'
                              if args.initial_adapter else 'new LoRA initialization; fresh optimizer and scheduler'),
            'runner_sha256':digest(__file__),
            'train_sha256':digest(args.train),'validation_sha256':digest(args.validation)}
    (args.output/'summary.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
    try:
        print('Verifying pinned model and encoding fixed data...',flush=True)
        record['model_manifest']=verify_model(args.model,args.model_manifest)
        assert torch.cuda.is_available() and torch.cuda.device_count()==1
        record['gpu']=torch.cuda.get_device_name(0)
        assert 'A800' in record['gpu'], 'Approved single A800 required'
        for p in ['torch','transformers','peft','accelerate','bitsandbytes']:
            record['packages'][p]=importlib.metadata.version(p)
        tokenizer=AutoTokenizer.from_pretrained(args.model,local_files_only=True)
        prompt=train[0]['messages'][0]['content']
        assert all(r['messages'][0]['content']==prompt for r in train+validation)
        train_tokens=[encode_training(tokenizer,prompt,r) for r in train]
        val_tokens=[encode_training(tokenizer,prompt,r) for r in validation]
        assert all(len(r['input_ids'])<=4096 for r in train_tokens+val_tokens),'No silent truncation'
        class Samples(torch.utils.data.Dataset):
            def __init__(self,rows):
                self.rows=rows
            def __len__(self):
                return len(self.rows)
            def __getitem__(self,i):
                return self.rows[i]
        torch.manual_seed(42)
        torch.cuda.reset_peak_memory_stats()
        model=AutoModelForCausalLM.from_pretrained(args.model,local_files_only=True,device_map={'':0},
            dtype=torch.bfloat16,attn_implementation='sdpa',
            quantization_config=BitsAndBytesConfig(load_in_4bit=True,bnb_4bit_quant_type='nf4',
                bnb_4bit_use_double_quant=True,bnb_4bit_compute_dtype=torch.bfloat16))
        model=prepare_model_for_kbit_training(model,use_gradient_checkpointing=True,
                       gradient_checkpointing_kwargs={'use_reentrant':False})
        if args.initial_adapter:
            from peft import PeftModel
            model=PeftModel.from_pretrained(model,args.initial_adapter,is_trainable=True)
            record['initial_adapter_sha256']=digest(args.initial_adapter/'adapter_model.safetensors')
        else:
            model=get_peft_model(model,LoraConfig(r=16,lora_alpha=32,lora_dropout=.05,
                                                 target_modules='all-linear',task_type='CAUSAL_LM'))
        model.config.use_cache=False
        def adapter_hashes():
            return {name:hashlib.sha256(param.detach().cpu().contiguous().view(torch.uint8).numpy().tobytes()).hexdigest()
                    for name,param in model.named_parameters() if param.requires_grad}
        before=adapter_hashes()
        assert before and all('lora_' in name for name in before), 'Only LoRA parameters may train'
        record['trainable_tensors']=len(before)
        record['trainable_parameters']=sum(p.numel() for p in model.parameters() if p.requires_grad)
        steps=math.ceil(len(train)/16)*2
        class StepCap(TrainerCallback):
            bad_metric_streak=0
            def on_log(self,args,state,control,logs=None,**kwargs):
                if logs and any(not math.isfinite(float(logs[k])) for k in ('loss','grad_norm','eval_loss') if k in logs):
                    raise FloatingPointError('Non-finite training metric; retain existing checkpoints')
                if logs and 'loss' in logs:
                    self.bad_metric_streak = self.bad_metric_streak+1 if (float(logs['loss'])>20 or float(logs.get('grad_norm',0))>1e6) else 0
                    if self.bad_metric_streak>=3:
                        raise FloatingPointError('Three consecutive extreme training metrics; retain existing checkpoints')
                return control
            def on_step_end(self,args,state,control,**kwargs):
                if state.global_step>=steps or time.time() >= deadline - 180:
                    control.should_training_stop=True
                    control.should_save=True
                    if time.time() >= deadline - 180:
                        control.should_evaluate=False
                return control
            def on_substep_end(self,args,state,control,**kwargs):
                if time.time() >= deadline - 180:
                    control.should_training_stop=True
                    control.should_save=True
                    control.should_evaluate=False
                return control
        options=TrainingArguments(output_dir=str(args.output/'checkpoints'),num_train_epochs=2,
            per_device_train_batch_size=1,per_device_eval_batch_size=1,gradient_accumulation_steps=16,
            learning_rate=config['learning_rate'],lr_scheduler_type='cosine',warmup_ratio=.05,bf16=True,
            gradient_checkpointing=True,gradient_checkpointing_kwargs={'use_reentrant':False},
            eval_strategy='steps',eval_steps=24,save_strategy='steps',save_steps=24,save_total_limit=3,
            logging_steps=1,logging_nan_inf_filter=False,report_to='none',seed=42,data_seed=42,optim='adamw_torch',
            remove_unused_columns=False,load_best_model_at_end=True,metric_for_best_model='eval_loss',
            greater_is_better=False,prediction_loss_only=True)
        trainer=Trainer(model=model,args=options,train_dataset=Samples(train_tokens),
                        eval_dataset=Samples(val_tokens),data_collator=default_data_collator,
                        callbacks=[StepCap()])
        record['resolved_training_arguments']=options.to_dict()
        record['abnormal_stop_policy']={'non_finite':'immediate stop',
            'extreme_loss_above':20,'extreme_grad_norm_above':1e6,'consecutive_logs':3}
        (args.output/'summary.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
        trainer.train()
        assert trainer.state.global_step<=steps,'Step budget exceeded'
        after=adapter_hashes()
        record['changed_adapter_tensors']=sum(before[name]!=after[name] for name in before)
        assert record['changed_adapter_tensors'] > 0, 'No Adapter change detected'
        trainer.save_model(str(args.output/'adapter'))
        tokenizer.save_pretrained(args.output/'adapter')
        record.update(status='completed' if trainer.state.global_step == steps else 'budget_stopped',optimizer_steps=trainer.state.global_step,
                      best_checkpoint=trainer.state.best_model_checkpoint,loss_log=trainer.state.log_history,
                      peak_allocated_GiB=torch.cuda.max_memory_allocated()/2**30,
                      peak_reserved_GiB=torch.cuda.max_memory_reserved()/2**30)
    except Exception:
        import traceback
        record.update(status='failed',error=traceback.format_exc())
        if 'trainer' in locals():
            record.update(optimizer_steps=trainer.state.global_step,loss_log=trainer.state.log_history)
        raise
    finally:
        record['elapsed_seconds']=time.perf_counter()-started
        (args.output/'summary.json').write_text(json.dumps(record,indent=2),encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ['config','train','validation','model','model-manifest','output']:
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--execute-training',action='store_true')
    parser.add_argument('--initial-adapter',type=Path)
    main(parser.parse_args())
