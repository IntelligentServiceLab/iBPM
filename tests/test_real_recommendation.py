"""Real recommendation adapter contract without model downloads or network calls."""

from types import SimpleNamespace

import pytest

from app.core.config import Settings
from app.schemas import ProcessAssistantRequest
from app.services.assistant import ProcessAssistantService
from app.services.generation import GenerationRouter
from app.services.recommender import RecommendationService


class FakeRetriever:
    def __init__(self, results):
        self.results = results
        self.calls = 0

    def search(self, query, top_k):
        self.calls += 1
        assert query == "rewritten query"
        assert top_k == 1
        return self.results


def make_service(monkeypatch, results):
    recommender = RecommendationService(Settings(flowseek_rerank_enabled=False))
    retriever = FakeRetriever(results)
    monkeypatch.setattr(recommender, "_initialize", lambda: None)
    recommender._rewriter = SimpleNamespace(rewrite=lambda _query: "rewritten query")
    recommender._retriever = retriever
    recommender._reranker = None
    assistant = ProcessAssistantService(recommender, GenerationRouter(provider=None))
    return assistant, retriever


@pytest.mark.parametrize("score", [0.0, 0.01, 0.47, 0.99])
def test_real_recommendation_reuses_candidates_for_classification(monkeypatch, score):
    assistant, retriever = make_service(
        monkeypatch,
        [{"process_id": "example.gv", "score": score, "text": "Example process"}],
    )

    response = assistant.assist(ProcessAssistantRequest(query="example"))

    assert response.status == "recommended"
    assert response.provider == "model2text"
    assert response.decision.calibration_status == "uncalibrated"
    assert response.decision.best_score == score
    assert response.candidates[0].detail_url == "/v1/process-models/example.gv"
    assert response.candidates[0].score_semantics == "hybrid_minmax_dense_bm25"
    assert retriever.calls == 1


def test_real_recommendation_empty_result_does_not_generate(monkeypatch):
    assistant, retriever = make_service(monkeypatch, [])

    response = assistant.assist(ProcessAssistantRequest(query="unknown"))

    assert response.status == "empty_candidates"
    assert response.candidates == []
    assert response.suggestion is None
    assert retriever.calls == 1
