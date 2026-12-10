"""Administrative identity pinning, separate from Provider structure policy."""
import json
import re
from pathlib import Path

ADAPTER_SHA = 'd404300e2092bec3735b54f4c728c39abc01261815637b4d02331e15f66658dc'
PROMPT_SHA = 'dee4a5da3d6de44f38e75f92d49c53de5c2820de9f3d7aabc90cddcab91bdc56'
MODEL_FILES_SHA = '9b0b6dfe2fe2ac20a6c560f4cfcc3b682815f9eaa9a283e40550df24aed0b60b'
MODEL_NAME = 'Llama-3.1-8B-Instruct+SFT-v1.2-checkpoint-72'
DEFAULT_IDENTITY = {'model': MODEL_NAME, 'adapter_sha256': ADAPTER_SHA,
                    'prompt_sha256': PROMPT_SHA, 'model_files_sha256': MODEL_FILES_SHA}


def load_identity(path=None):
    identity = json.loads(Path(path).read_text(encoding='utf-8')) if path else dict(DEFAULT_IDENTITY)
    if set(identity) != set(DEFAULT_IDENTITY) or not isinstance(identity['model'], str) or not 0 < len(identity['model']) <= 200:
        raise ValueError('Invalid model identity manifest')
    if any(not isinstance(identity[k], str) or not re.fullmatch('[0-9a-f]{64}', identity[k])
           for k in ('adapter_sha256', 'prompt_sha256', 'model_files_sha256')):
        raise ValueError('Invalid model identity fingerprint')
    return identity
