"""Construct authorized corpora before unchanged BM25/dense/reranking routines."""
import copy

import numpy as np

from app.services.auth_context import principal
from app.services.baseline_catalog import catalog
from app.services.library_pipeline import active_snapshot, embedding_space
from app.services.library_store import LibraryNotFoundError


def private_snapshot_view(retriever, settings):
    """Demo-only view: no baseline catalogue, cache, or cross-user state."""
    user = principal.get()
    if user is None:
        raise LibraryNotFoundError("Login required for private retrieval")
    from urllib.parse import urlsplit
    actual = str(retriever.client.base_url).rstrip("/")
    expected = (settings.openai_base_url or "https://api.openai.com/v1").rstrip("/")
    if urlsplit(actual) != urlsplit(expected):
        raise ValueError("Query and document embedding providers differ")
    snapshot = active_snapshot(settings.process_library_db_path, embedding_space(settings), user.library_id)
    rows = snapshot["rows"] if snapshot else []
    view = copy.copy(retriever)
    view.corpus_ids = [r["process_id"] for r in rows]
    view.corpus_texts = [r["text"] for r in rows]
    view.corpus_dense_embeddings = np.asarray([r["vector"] for r in rows], dtype=np.float32).reshape((-1, 3072))
    if rows:
        view._build_bm25_index(view.corpus_texts)
    return view, {r["process_id"]: {"version_id": r["version_id"], "snapshot_id": snapshot["snapshot_id"]} for r in rows}


def authorized_view(retriever, settings):
    user = principal.get()
    if user is None:
        raise LibraryNotFoundError("Login required for private retrieval")
    # Explicit public admission, including membership matching the actually loaded cache.
    manifest, asset_id = catalog(settings)
    public_ids = [i['process_id'] for i in manifest['items']]
    if retriever.corpus_ids != public_ids:
        raise ValueError("Loaded directory index differs from admitted public assets")
    view = copy.copy(retriever)
    snapshot = active_snapshot(settings.process_library_db_path, embedding_space(settings), user.library_id)
    rows = snapshot['rows'] if snapshot else []
    view.corpus_ids = list(public_ids) + [r['process_id'] for r in rows]
    view.corpus_texts = list(retriever.corpus_texts) + [r['text'] for r in rows]
    view.corpus_dense_embeddings = np.concatenate([retriever.corpus_dense_embeddings,
        np.asarray([r['vector'] for r in rows], dtype=np.float32).reshape((-1, 3072))])
    if len(set(view.corpus_ids)) != len(view.corpus_ids):
        raise ValueError("Authorized corpus identity collision")
    view._build_bm25_index(view.corpus_texts)
    pinned = {r['process_id']: {'version_id': r['version_id'], 'snapshot_id': snapshot['snapshot_id']} for r in rows}
    for key in public_ids:
        pinned[key] = {'snapshot_id': asset_id}
    return view, pinned
