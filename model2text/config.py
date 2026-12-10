import os

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL") or "https://api.deepseek.com/v1"
LLM_MODEL_NAME = "deepseek-chat"
TEMPERATURE = 0.7
TEMPERATURE_RERANK = 0.1

EMBEDDING_MODEL_NAME = "text-embedding-3-large"
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL")

DENSE_WEIGHT = 0.8

LLAMA3_BASE_MODEL_PATH = os.getenv(
    "LLAMA3_BASE_MODEL_PATH",
    os.path.join(".", "models", "Meta-Llama-3-8B-Instruct"),
)
LLAMA3_LORA_PATH = os.getenv(
    "LLAMA3_LORA_PATH",
    os.path.join(".", "models", "lora-adapter"),
)
LLAMA3_MAX_NEW_TOKENS = 512
LLAMA3_TEMPERATURE = 0.6
LLAMA3_TOP_P = 0.9
