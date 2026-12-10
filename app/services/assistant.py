"""Unified recommendation-first process assistant orchestration."""

from __future__ import annotations

from dataclasses import dataclass

from app.schemas import (
    AssistantDecision,
    ProcessAssistantRequest,
    ProcessAssistantResponse,
    ProcessCapabilities,
    ProcessRecommendation,
)
from app.services.generation import GenerationRouter
from app.services.recommendation_provider import RecommendationProvider
from app.services.recommender import RecommendationBackendError


def _with_editability(candidate: ProcessRecommendation) -> ProcessRecommendation:
    """Describe preview/edit capabilities without conflating DOT with BPMN."""

    editor_representation = candidate.editor_representation
    if (
        editor_representation is None
        and candidate.representation is not None
        and candidate.representation.format == "bpmn_xml"
    ):
        editor_representation = candidate.representation
    editability = (
        "editable"
        if editor_representation is not None and editor_representation.format == "bpmn_xml"
        else "preview_only"
    )
    update: dict[str, object] = {
        "editor_representation": editor_representation,
        "editability": editability,
    }
    if candidate.process_id.lower().endswith((".gv", ".dot")):
        update.update(
            {
                "notation": "workflow_graph",
                "notation_confidence": 1.0,
                "source_format": "dot",
                "capabilities": ProcessCapabilities(preview=True, edit=False, export=["dot"]),
                "detail_url": f"/v1/process-models/{candidate.process_id}",
            }
        )
    elif editor_representation is not None and editor_representation.format == "bpmn_xml":
        update.update(
            {
                "notation": "bpmn",
                "notation_confidence": 1.0,
                "source_format": "bpmn_xml",
                "capabilities": ProcessCapabilities(
                    preview=True,
                    edit=True,
                    export=["bpmn_xml"],
                ),
            }
        )
    return candidate.model_copy(update=update)


@dataclass
class ProcessAssistantService:
    """Show the first reference candidate without semantic acceptance gating."""

    recommender: RecommendationProvider
    generation_router: GenerationRouter

    def assist(self, request: ProcessAssistantRequest) -> ProcessAssistantResponse:
        """Return candidates or a reviewable generated suggestion without draft mutation."""

        candidates: list[ProcessRecommendation] = []
        if request.strategy == "recommendation_first":
            try:
                search = getattr(self.recommender, "assistant_recommend", None)
                candidates = [
                    _with_editability(candidate)
                    for candidate in (
                        search(request.query) if search is not None
                        else self.recommender.recommend(request.query, 1, False)
                    )
                ]
                candidates = candidates[:1]
                outcome = "recommended" if candidates else "empty_candidates"
            except RecommendationBackendError as exc:
                return ProcessAssistantResponse(
                    query=request.query,
                    status="recommendation_unavailable",
                    strategy_used=request.strategy,
                    provider=getattr(self.recommender, "provider_name", None),
                    decision=AssistantDecision(
                        fallback_reason=str(exc),
                    ),
                )

            return ProcessAssistantResponse(
                query=request.query,
                status=outcome,
                strategy_used=request.strategy,
                provider=getattr(self.recommender, "provider_name", None),
                candidates=candidates,
                decision=AssistantDecision(
                    best_score=candidates[0].score if candidates else None,
                    decision_source="candidate_presence",
                    calibration_status=getattr(
                        self.recommender, "calibration_status", "uncalibrated"
                    ),
                    fallback_reason=(
                        outcome
                        if outcome == "empty_candidates"
                        else None
                    ),
                ),
            )

        from app.schemas import GenerationRequest

        generation = self.generation_router.route(
            GenerationRequest(
                query=request.query,
                explicit_user_action=request.explicit_user_action,
                intent=request.intent,
                draft=request.draft,
                selected_element_ids=request.selected_element_ids,
                session_messages=request.session_messages,
                candidates=[],
                target_notation=request.target_notation,
                accepted_formats=request.accepted_formats,
            )
        )
        status = {
            "generated": "generated",
            "generation_not_configured": "generation_not_configured",
            "generation_failed": "generation_failed",
            "recommendation": "recommended",
            "not_configured": "generation_not_configured",
        }[generation.status]
        return ProcessAssistantResponse(
            query=request.query,
            status=status,
            strategy_used=request.strategy,
            provider=getattr(self.recommender, "provider_name", None),
            candidates=candidates,
            suggestion=generation.suggestion,
            decision=AssistantDecision(
                fallback_reason=generation.fallback_reason,
            ),
        )
