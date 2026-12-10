import os

import numpy as np
import torch

from .config import DENSE_WEIGHT, EMBEDDING_MODEL_NAME, OPENAI_API_KEY, OPENAI_BASE_URL


class SemanticRetriever:
    def __init__(self, client=None):
        if not 0.0 <= DENSE_WEIGHT <= 1.0:
            raise ValueError("DENSE_WEIGHT must be between 0.0 and 1.0")

        from openai import OpenAI

        if client is None and not OPENAI_API_KEY:
            raise ValueError(
                "OPENAI_API_KEY is not set. Please set it before running the experiment."
            )

        self.client = client or OpenAI(api_key=OPENAI_API_KEY, base_url=OPENAI_BASE_URL)
        self.corpus_dense_embeddings = None
        self.bm25 = None
        self.bm25_corpus_tokenized = None
        self.corpus_ids = []
        self.corpus_texts = []

        print(f"Initializing OpenAI Embedding API: {EMBEDDING_MODEL_NAME}")
        print("  Retrieval: dense cosine + BM25")
        print(f"  Fusion: min-max weighted sum (dense={DENSE_WEIGHT:.2f})")

    def index_documents(self, process_data_list):
        texts = [item["text"] for item in process_data_list]
        self.corpus_ids = [item["id"] for item in process_data_list]
        self.corpus_texts = texts

        print(f"Encoding {len(texts)} documents via OpenAI API ({EMBEDDING_MODEL_NAME})...")
        batch_size = 100
        all_embeddings = []
        for i in range(0, len(texts), batch_size):
            batch = texts[i:i + batch_size]
            response = self.client.embeddings.create(
                model=EMBEDDING_MODEL_NAME,
                input=batch,
            )
            all_embeddings.extend(item.embedding for item in response.data)
            print(f"    Encoded {min(i + batch_size, len(texts))}/{len(texts)} documents")

        self.corpus_dense_embeddings = np.array(all_embeddings, dtype=np.float32)
        print(f"   Dense embeddings shape: {self.corpus_dense_embeddings.shape}")

        self._build_bm25_index(texts)
        print("Indexing complete.")

    def save_index(self, cache_path):
        if self.corpus_dense_embeddings is None:
            raise ValueError("No embeddings to save. Call index_documents() first.")
        if self.bm25 is None:
            raise ValueError("No BM25 index to save. Call index_documents() first.")

        cache_data = {
            "version": "main_hybrid_retrieval_v1",
            "model_name": EMBEDDING_MODEL_NAME,
            "dense_weight": DENSE_WEIGHT,
            "dense_embeddings": self.corpus_dense_embeddings,
            "ids": self.corpus_ids,
            "texts": self.corpus_texts,
        }
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        torch.save(cache_data, cache_path)
        print(f"Saved index to {cache_path}")

    def load_index(self, cache_path, process_data_list=None):
        if not os.path.exists(cache_path):
            print(f"  No embedding cache found at {cache_path}")
            return False
        try:
            print(f"  Loading embedding cache from {cache_path}...")
            cache_data = torch.load(cache_path, map_location="cpu", weights_only=False)

            if cache_data.get("model_name") != EMBEDDING_MODEL_NAME:
                print("   Cache was built with a different embedding model. Rebuilding...")
                return False

            if cache_data.get("dense_embeddings") is None:
                print("   Cache does not contain dense embeddings. Rebuilding...")
                return False

            if process_data_list is not None:
                cached_ids = set(cache_data["ids"])
                current_ids = {item["id"] for item in process_data_list}
                if cached_ids != current_ids:
                    print(
                        f"   Cache mismatch: {len(cached_ids)} cached vs "
                        f"{len(current_ids)} current. Rebuilding..."
                    )
                    return False

            self.corpus_dense_embeddings = cache_data["dense_embeddings"]
            self.corpus_ids = cache_data["ids"]
            self.corpus_texts = cache_data["texts"]
            dim = self.corpus_dense_embeddings.shape[1]
            print(f"   Loaded {len(self.corpus_ids)} embeddings from cache (dim={dim})")

            self._build_bm25_index(self.corpus_texts)
            return True

        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            print(f"   Failed to load cache: {exc!s}")
            return False

    def _build_bm25_index(self, texts):
        from rank_bm25 import BM25Okapi

        print(f"  Building BM25 index for {len(texts)} documents...")
        self.bm25_corpus_tokenized = [doc.lower().split() for doc in texts]
        self.bm25 = BM25Okapi(self.bm25_corpus_tokenized)
        avg_len = np.mean([len(d) for d in self.bm25_corpus_tokenized])
        print(f"   BM25 index built (avg doc length: {avg_len:.0f} tokens)")

    def _compute_bm25_scores(self, query_text):
        return self.bm25.get_scores(query_text.lower().split()).astype(np.float32)

    @staticmethod
    def _minmax_normalize(scores):
        scores = np.asarray(scores, dtype=np.float64)
        score_min = np.min(scores)
        score_max = np.max(scores)
        denominator = score_max - score_min
        if denominator <= 1e-12:
            return np.zeros_like(scores, dtype=np.float64)
        return (scores - score_min) / denominator

    def _fuse_scores(self, dense_scores, bm25_scores):
        dense_norm = self._minmax_normalize(dense_scores)
        bm25_norm = self._minmax_normalize(bm25_scores)
        return DENSE_WEIGHT * dense_norm + (1.0 - DENSE_WEIGHT) * bm25_norm

    def _encode_query(self, query_text):
        response = self.client.embeddings.create(
            model=EMBEDDING_MODEL_NAME,
            input=[query_text],
        )
        query_vec = np.array(response.data[0].embedding, dtype=np.float32).reshape(1, -1)
        dense_scores = np.dot(self.corpus_dense_embeddings, query_vec.T).squeeze()
        bm25_scores = self._compute_bm25_scores(query_text)
        return dense_scores, bm25_scores

    def search(self, user_query, top_k=5):
        if self.corpus_dense_embeddings is None:
            raise ValueError("Dense index is empty. Call index_documents() first.")
        if self.bm25 is None:
            raise ValueError("BM25 index is empty. Call index_documents() first.")

        dense_scores, bm25_scores = self._encode_query(user_query)
        final_scores = self._fuse_scores(dense_scores, bm25_scores)

        top_k = min(top_k, len(self.corpus_ids))
        top_indices = np.argsort(final_scores)[::-1][:top_k]

        return [
            {
                "process_id": self.corpus_ids[idx],
                "score": float(final_scores[idx]),
                "dense_score": float(dense_scores[idx]),
                "sparse_score": float(bm25_scores[idx]),
                "text": self.corpus_texts[idx],
            }
            for idx in top_indices
        ]
