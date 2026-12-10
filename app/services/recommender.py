"""Recommendation orchestration around the official Model2Text modules.

The adapter is deliberately lazy: importing the API must not load torch, a
local LLaMA checkpoint, or make a network request. This keeps health checks,
OpenAPI generation, and local development usable before caches/models exist.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.config import Settings
from app.schemas import ProcessRecommendation

LOGGER = logging.getLogger(__name__)


class RecommendationBackendError(RuntimeError):
    """Raised when the configured recommendation backend cannot serve a request."""


class RecommendationService:
    """Lazy adapter for the repository's two-stage recommendation pipeline."""

    provider_name = "model2text"
    decision_source = "candidate_presence"
    calibration_status = "uncalibrated"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._retriever: Any = None
        self._rewriter: Any = None
        self._reranker: Any = None
        self._initialized = False

    def assistant_recommend(self, query: str) -> list[ProcessRecommendation]:
        """Rerank a useful pool, then expose only its best candidate to the workbench."""
        enabled = self.settings.flowseek_rerank_enabled
        pool_size = self.settings.flowseek_recommendation_pool_size if enabled else 1
        return self.recommend(query, pool_size, enabled)[:1]

    def _initialize(self) -> None:
        if self._initialized:
            return
        if not self.settings.flowseek_recommendation_enabled:
            raise RecommendationBackendError(
                "Recommendation backend is disabled. Set FLOWSEEK_RECOMMENDATION_ENABLED=true."
            )

        if self.settings.flowseek_library_only:
            if self.settings.auth_mode != "session" or not self.settings.process_library_index_enabled:
                raise RecommendationBackendError("Library-only requires session auth and indexing")
            from app.services.library_pipeline import remote_retriever
            from model2text.query_rewriter import QueryRewriter
            self._retriever = remote_retriever(self.settings)
            self._rewriter = QueryRewriter(persist_cache=False)
            if self.settings.flowseek_rerank_enabled:
                from model2text.reranker import ProcessReranker
                self._reranker = ProcessReranker()
                self._reranker.strict = self.settings.flowseek_recommendation_judge == "deepseek"
            self._initialized = True
            return

        from pathlib import Path

        dataset_dir = Path(self.settings.flowseek_dataset_dir)
        if not dataset_dir.exists():
            raise RecommendationBackendError(f"Dataset directory does not exist: {dataset_dir}")

        try:
            # Imports remain local so API startup does not require provider dependencies.
            from model2text.pipeline import load_cached_pipeline

            context = load_cached_pipeline(
                dataset_dir,
                self.settings.flowseek_cache_dir,
                rerank_enabled=self.settings.flowseek_rerank_enabled,
                persist_rewrite_cache=self.settings.auth_mode != "session",
            )
            self._retriever = context["retriever"]
            self._rewriter = context["rewriter"]
            self._reranker = context["reranker"]
            if self._reranker is not None:
                self._reranker.strict = self.settings.flowseek_recommendation_judge == "deepseek"
        except Exception as exc:  # pragma: no cover - provider/model dependent
            raise RecommendationBackendError(str(exc)) from exc
        self._initialized = True

    def recommend(self, query: str, top_k: int, rerank: bool = True) -> list[ProcessRecommendation]:
        """Return ranked repository models for ``query``.

        Index construction is intentionally a separate command in the next
        milestone. Until a cache exists this method reports a clear backend
        error instead of silently rebuilding a 1,200-model index per request.
        """

        self._initialize()
        try:
            retriever, pinned = self._retriever, {}
            from app.services.auth_context import principal
            rewriter = self._rewriter
            if self.settings.flowseek_library_only:
                from app.services.authorized_retrieval import private_snapshot_view
                retriever, pinned = private_snapshot_view(retriever, self.settings)
                if not retriever.corpus_ids:
                    return []
                import copy
                rewriter = copy.copy(self._rewriter)
                rewriter._cache = {}
                rewriter.persist_cache = False
            elif principal.get() is not None:
                import copy

                from app.services.authorized_retrieval import authorized_view
                retriever, pinned = authorized_view(retriever, self.settings)
                rewriter = copy.copy(self._rewriter)
                rewriter._cache = {}
                rewriter.persist_cache = False
            elif self.settings.process_library_index_enabled:
                from app.services.library_pipeline import with_library_snapshot
                retriever, pinned = with_library_snapshot(retriever, self.settings)
            rewritten = rewriter.rewrite(query)
            results = retriever.search(rewritten, top_k=top_k)
            if rerank and self._reranker is not None:
                results = self._reranker.rerank(query, results)
        except Exception as exc:  # External rewrite, embedding, and rerank calls.
            raise RecommendationBackendError(str(exc)) from exc
        return [
            ProcessRecommendation(
                process_id=item["process_id"],
                **pinned.get(item["process_id"], {}),
                score=float(item.get("score", 0.0)),
                rank=rank,
                provider=self.provider_name,
                score_semantics="hybrid_minmax_dense_bm25",
                description=item.get("text"),
            )
            for rank, item in enumerate(results[:top_k], 1)
        ]

    def classify(
        self, query: str, candidates: list[ProcessRecommendation] | None = None
    ) -> str:
        """Treat any candidate as a reference, without a model review or threshold."""

        if candidates is None:
            raise ValueError("Real recommendation classification requires request candidates")
        return "recommended" if candidates else "empty_candidates"
