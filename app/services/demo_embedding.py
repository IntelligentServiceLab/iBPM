"""Demo-only safe request receipts; an API model label is not upstream proof."""
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace


class AuditedEmbeddingClient:
    def __init__(self, client, audit_dir):
        self._client = client
        self.base_url = client.base_url
        self.audit_dir = Path(audit_dir)
        self.embeddings = SimpleNamespace(create=self.create)

    def create(self, *, model, input):
        from model2text.config import EMBEDDING_MODEL_NAME
        if model != EMBEDDING_MODEL_NAME:
            raise ValueError('Unexpected embedding request model')
        result = self._client.embeddings.create(model=model, input=input)
        returned = getattr(result, 'model', None)
        if returned and returned != model:
            raise ValueError('Embedding response model differs; verify provider alias before acceptance')
        if len(result.data) != len(input):
            raise ValueError('Embedding response count mismatch')
        for index, item in enumerate(result.data):
            if item.index != index or len(item.embedding) != 3072 or not all(math.isfinite(v) for v in item.embedding):
                raise ValueError('Invalid embedding dimensions, order or values')
        self.audit_dir.mkdir(parents=True, exist_ok=True)
        receipt = {'endpoint': str(self.base_url).rstrip('/'), 'requested_model': model,
            'response_model': returned, 'dimensions': 3072, 'request_id': getattr(result, '_request_id', None),
            'input_sha256': [hashlib.sha256(t.encode()).hexdigest() for t in input],
            'vector_sha256': [hashlib.sha256(json.dumps(v.embedding, separators=(',', ':')).encode()).hexdigest() for v in result.data],
            'upstream_identity': 'not_verified_requires_provider_evidence', 'evidence_kind': 'real_embedding_http_response'}
        import uuid
        (self.audit_dir / (uuid.uuid4().hex + '.json')).write_text(json.dumps(receipt, indent=2), encoding='utf-8')
        return result
