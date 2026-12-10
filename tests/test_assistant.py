"""Tests for the unified process-assistant routing boundary."""

from app.schemas import (
    GenerationProvenance,
    GenerationSuggestion,
    ProcessAssistantRequest,
    ProcessGraph,
    ProcessGraphEdge,
    ProcessGraphNode,
    ProcessRecommendation,
    ProcessRepresentation,
)
from app.services.assistant import ProcessAssistantService
from app.services.generation import GenerationRouter
from app.services.recommender import RecommendationBackendError


class FakeRecommender:
    """Deterministic repository double."""

    def __init__(self, candidates=None, failure: str | None = None, status="recommended") -> None:
        self.provider_name = "fake_repository"
        self.candidates = candidates or []
        self.failure = failure
        self.calls = 0
        self.status = status
        self.decision_source = "deterministic_mock"
        self.calibration_status = "uncalibrated"

    def classify(self, _query: str, _candidates=None):
        return self.status

    def recommend(self, _query: str, _top_k: int, _rerank: bool):
        self.calls += 1
        if self.failure:
            raise RecommendationBackendError(self.failure)
        return self.candidates


class FakeProcessGenerator:
    """ProcessGraph Provider double unrelated to Model2Text description generation."""

    provider_name = "fake-process-generator"
    model_name = "future-generator"

    def __init__(self, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail
        self.last_request = None

    def generate(self, request):
        self.calls += 1
        self.last_request = request
        if self.fail:
            raise RuntimeError("generator failed")
        return GenerationSuggestion(
            format="process_graph_json",
            graph=ProcessGraph(
                notation="workflow_graph",
                nodes=[
                    ProcessGraphNode(id="start", kind="start_event"),
                    ProcessGraphNode(id="task", kind="activity", label="审批"),
                    ProcessGraphNode(id="end", kind="end_event"),
                ],
                edges=[
                    ProcessGraphEdge(id="e1", source="start", target="task"),
                    ProcessGraphEdge(id="e2", source="task", target="end"),
                ],
            ),
            target_notation="workflow_graph",
            provenance=GenerationProvenance(
                provider=self.provider_name,
                model=self.model_name,
            ),
            validation_status="passed",
        )


def make_candidate(score: float, representation=None) -> ProcessRecommendation:
    return ProcessRecommendation(
        process_id="repository.gv",
        score=score,
        description="demo",
        representation=representation,
    )


def make_service(recommender, provider=None) -> ProcessAssistantService:
    return ProcessAssistantService(
        recommender=recommender,
        generation_router=GenerationRouter(provider=provider),
    )


def test_high_match_bypasses_text_to_bpmn_provider() -> None:
    provider = FakeProcessGenerator()
    response = make_service(FakeRecommender([make_candidate(0.91)]), provider).assist(
        ProcessAssistantRequest(query="采购审批")
    )
    assert response.status == "recommended"
    assert provider.calls == 0
    assert response.candidates[0].editability == "preview_only"
    assert response.decision.decision_source == "candidate_presence"


def test_low_match_is_displayed_without_generation() -> None:
    provider = FakeProcessGenerator()
    response = make_service(FakeRecommender([make_candidate(0.42)], status="low_match"), provider).assist(
        ProcessAssistantRequest(
            query="修改审批",
            intent="modify",
            selected_element_ids=["Task_1"],
        )
    )
    assert response.status == "recommended"
    assert provider.calls == 0
    assert response.candidates[0].score == 0.42
    assert response.decision.calibration_status == "uncalibrated"
    assert response.decision.requires_user_confirmation is True


def test_empty_demo_result_does_not_fall_back_to_generation() -> None:
    provider = FakeProcessGenerator()
    response = make_service(FakeRecommender([], status="empty_candidates"), provider).assist(
        ProcessAssistantRequest(query="unavailable workflow")
    )
    assert response.status == "empty_candidates"
    assert response.decision.fallback_reason == "empty_candidates"
    assert provider.calls == 0


def test_direct_generation_skips_repository() -> None:
    provider = FakeProcessGenerator()
    recommender = FakeRecommender([make_candidate(0.99)])
    response = make_service(recommender, provider).assist(
        ProcessAssistantRequest(
            query="生成流程", strategy="generation_only", explicit_user_action=True
        )
    )
    assert response.status == "generated"
    assert recommender.calls == 0
    assert provider.calls == 1


def test_recommendation_unavailability_does_not_fall_back() -> None:
    provider = FakeProcessGenerator()
    response = make_service(FakeRecommender(failure="cache missing"), provider).assist(
        ProcessAssistantRequest(query="采购审批")
    )
    assert response.status == "recommendation_unavailable"
    assert provider.calls == 0
    assert response.decision.fallback_reason == "cache missing"


def test_missing_and_failed_generation_are_explicit() -> None:
    missing = make_service(FakeRecommender([])).assist(
        ProcessAssistantRequest(
            query="生成流程", strategy="generation_only", explicit_user_action=True
        )
    )
    assert missing.status == "generation_not_configured"

    failed = make_service(FakeRecommender([]), FakeProcessGenerator(fail=True)).assist(
        ProcessAssistantRequest(
            query="生成流程", strategy="generation_only", explicit_user_action=True
        )
    )
    assert failed.status == "generation_failed"
    assert failed.suggestion is None


def test_bpmn_candidate_is_marked_editable() -> None:
    representation = ProcessRepresentation(format="bpmn_xml", content="<bpmn:definitions />")
    response = make_service(FakeRecommender([make_candidate(0.95, representation)])).assist(
        ProcessAssistantRequest(query="采购审批")
    )
    assert response.candidates[0].editability == "editable"
    assert response.candidates[0].editor_representation == representation
