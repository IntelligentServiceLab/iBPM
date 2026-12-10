import re
import os

import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

from .config import (
    LLAMA3_BASE_MODEL_PATH,
    LLAMA3_LORA_PATH,
    LLAMA3_MAX_NEW_TOKENS,
    LLAMA3_TEMPERATURE,
    LLAMA3_TOP_P,
)
from .dot_utils import clean_dot_for_model, remove_reference_labels

INSTRUCTION = (
    "Analyze the provided Graphviz code of a business process. "
    "Generate a precise textual description. You must explicitly articulate "
    "the control-flow logic, distinguishing between sequential steps, "
    "parallel execution (AND gateways), exclusive choices (XOR gateways), "
    "and loops. Ensure the description captures both the structure and the "
    "semantic content of the activities."
)


class NarrativeGenerationError(RuntimeError):
    """Raised when the local model cannot produce a process description."""


class LLaMA3NarrativeGenerator:

    def __init__(
        self,
        base_model_path: str | None = None,
        lora_path: str | None = None,
    ) -> None:
        base_model_path = base_model_path or LLAMA3_BASE_MODEL_PATH
        lora_path = lora_path or LLAMA3_LORA_PATH

        print(f"Loading LLaMA3 tokenizer from {base_model_path} ...")
        self.tokenizer = AutoTokenizer.from_pretrained(base_model_path)

        print("Loading LLaMA3 base model (4-bit quantized) ...")
        quant_config = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_compute_dtype=torch.bfloat16,
            bnb_4bit_quant_type="nf4",
        )
        base_model = AutoModelForCausalLM.from_pretrained(
            base_model_path,
            device_map="auto",
            quantization_config=quant_config,
            torch_dtype=torch.bfloat16,
        )

        print(f"Applying LoRA adapter from {lora_path} ...")
        self.model = PeftModel.from_pretrained(base_model, lora_path)
        self.model.eval()
        if os.getenv('FLOWSEEK_REQUIRE_GPU') == '1':
            if not torch.cuda.is_available() or any(p.device.type != 'cuda' for p in self.model.parameters()):
                raise NarrativeGenerationError('Demo requires all model parameters on CUDA; CPU offload rejected')

        self.terminators = [
            self.tokenizer.eos_token_id,
            self.tokenizer.convert_tokens_to_ids("<|eot_id|>"),
        ]

        print("[OK] LLaMA3 NarrativeGenerator ready.")

    @staticmethod
    def prepare_input(gv_file_path: str) -> str:
        with open(gv_file_path, "r", encoding="utf-8") as f:
            content = f.read()
        dot_code = remove_reference_labels(content)
        cleaned = clean_dot_for_model(dot_code)
        return cleaned

    def generate_narrative(self, cleaned_dot_str: str) -> str:
        try:
            messages = [
                {"role": "system", "content": INSTRUCTION},
                {"role": "user", "content": cleaned_dot_str},
            ]

            input_ids = self.tokenizer.apply_chat_template(
                messages,
                add_generation_prompt=True,
                return_tensors="pt",
            ).to(self.model.device)

            with torch.no_grad():
                outputs = self.model.generate(
                    input_ids,
                    attention_mask=torch.ones_like(input_ids),
                    max_new_tokens=LLAMA3_MAX_NEW_TOKENS,
                    eos_token_id=self.terminators,
                    pad_token_id=self.tokenizer.eos_token_id,
                    temperature=LLAMA3_TEMPERATURE,
                    top_p=LLAMA3_TOP_P,
                    do_sample=LLAMA3_TEMPERATURE > 0,
                    repetition_penalty=1.0,
                )

            response_ids = outputs[0][input_ids.shape[-1]:]
            description = self.tokenizer.decode(response_ids, skip_special_tokens=True)
            description = self._clean_generated_text(description)
            return description

        except Exception as exc:
            raise NarrativeGenerationError(f"LLaMA3 generation failed: {exc!s}") from exc

    @staticmethod
    def _clean_generated_text(text: str) -> str:
        text = text.replace("\n", " ")
        text = text.replace("\r", " ")
        text = text.replace("\t", " ")

        text = text.replace("\\n", " ")
        text = text.replace("\\t", " ")
        text = text.replace("\\r", " ")

        text = re.sub(r' {2,}', ' ', text)
        text = text.strip()

        return text


if __name__ == "__main__":
    generator = LLaMA3NarrativeGenerator()

    test_gv = "./datasets/gv/accounts_receivable_process_0.gv"
    print(f"\n--- Testing with {test_gv} ---")

    cleaned_dot = LLaMA3NarrativeGenerator.prepare_input(test_gv)
    print("=== Cleaned DOT Input ===")
    print(cleaned_dot[:-500])
    print("...")

    desc = generator.generate_narrative(cleaned_dot)
    print("\n=== Generated Description ===")
    print(desc)
