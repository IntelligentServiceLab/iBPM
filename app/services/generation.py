"""Provider-neutral generation boundary and recommendation-first routing."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from app.schemas import (
    GenerationProvenance,
    GenerationRequest,
    GenerationResponse,
    GenerationSuggestion,
    ProcessRepresentation,
)
from app.services.mock_process_graphs import mock_process_graph
from app.services.process_graph_to_bpmn import (
    ProcessGraphToBpmnError,
    convert_process_graph_to_bpmn,
)
from app.services.process_library import BpmnValidationError, validate_bpmn_xml
from app.services.process_representation import resolve_target_notation, validate_process_graph
from app.services.qwen_generation import QwenGenerationError

LOG = logging.getLogger(__name__)

MOCK_BPMN_XML = """<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"
  xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"
  xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
  xmlns:di="http://www.omg.org/spec/DD/20100524/DI"
  id="Definitions_Mock" targetNamespace="http://flowseek.local/mock">
  <bpmn:process id="Process_Mock" name="Generated Request Handling" isExecutable="false">
    <bpmn:startEvent id="StartEvent_1" name="Start"><bpmn:outgoing>Flow_1</bpmn:outgoing></bpmn:startEvent>
    <bpmn:task id="Task_Receive" name="Receive request"><bpmn:incoming>Flow_1</bpmn:incoming><bpmn:outgoing>Flow_2</bpmn:outgoing></bpmn:task>
    <bpmn:task id="Task_Review" name="Review request"><bpmn:incoming>Flow_2</bpmn:incoming><bpmn:outgoing>Flow_3</bpmn:outgoing></bpmn:task>
    <bpmn:task id="Task_Complete" name="Complete processing"><bpmn:incoming>Flow_3</bpmn:incoming><bpmn:outgoing>Flow_4</bpmn:outgoing></bpmn:task>
    <bpmn:endEvent id="EndEvent_1" name="End"><bpmn:incoming>Flow_4</bpmn:incoming></bpmn:endEvent>
    <bpmn:sequenceFlow id="Flow_1" sourceRef="StartEvent_1" targetRef="Task_Receive" />
    <bpmn:sequenceFlow id="Flow_2" sourceRef="Task_Receive" targetRef="Task_Review" />
    <bpmn:sequenceFlow id="Flow_3" sourceRef="Task_Review" targetRef="Task_Complete" />
    <bpmn:sequenceFlow id="Flow_4" sourceRef="Task_Complete" targetRef="EndEvent_1" />
  </bpmn:process>
  <bpmndi:BPMNDiagram id="BPMNDiagram_Mock"><bpmndi:BPMNPlane id="BPMNPlane_Mock" bpmnElement="Process_Mock">
    <bpmndi:BPMNShape id="StartEvent_1_di" bpmnElement="StartEvent_1"><dc:Bounds x="80" y="122" width="36" height="36" /></bpmndi:BPMNShape>
    <bpmndi:BPMNShape id="Task_Receive_di" bpmnElement="Task_Receive"><dc:Bounds x="160" y="100" width="110" height="80" /></bpmndi:BPMNShape>
    <bpmndi:BPMNShape id="Task_Review_di" bpmnElement="Task_Review"><dc:Bounds x="320" y="100" width="110" height="80" /></bpmndi:BPMNShape>
    <bpmndi:BPMNShape id="Task_Complete_di" bpmnElement="Task_Complete"><dc:Bounds x="480" y="100" width="120" height="80" /></bpmndi:BPMNShape>
    <bpmndi:BPMNShape id="EndEvent_1_di" bpmnElement="EndEvent_1"><dc:Bounds x="650" y="122" width="36" height="36" /></bpmndi:BPMNShape>
    <bpmndi:BPMNEdge id="Flow_1_di" bpmnElement="Flow_1"><di:waypoint x="116" y="140" /><di:waypoint x="160" y="140" /></bpmndi:BPMNEdge>
    <bpmndi:BPMNEdge id="Flow_2_di" bpmnElement="Flow_2"><di:waypoint x="270" y="140" /><di:waypoint x="320" y="140" /></bpmndi:BPMNEdge>
    <bpmndi:BPMNEdge id="Flow_3_di" bpmnElement="Flow_3"><di:waypoint x="430" y="140" /><di:waypoint x="480" y="140" /></bpmndi:BPMNEdge>
    <bpmndi:BPMNEdge id="Flow_4_di" bpmnElement="Flow_4"><di:waypoint x="600" y="140" /><di:waypoint x="650" y="140" /></bpmndi:BPMNEdge>
  </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</bpmn:definitions>"""


class ProcessGenerator(Protocol):
    """Interface implemented by a future hosted or local generation provider."""

    provider_name: str
    model_name: str

    def generate(self, request: GenerationRequest) -> GenerationSuggestion:
        """Return a validated, reviewable suggestion for the current draft."""


class DeterministicMockGenerationProvider:
    """Return one fixed BPMN document without interpreting the request text."""

    provider_name = "deterministic_mock"
    model_name = "fixed_bpmn_fixture_v1"

    def generate(self, request: GenerationRequest) -> GenerationSuggestion:
        del request
        return GenerationSuggestion(
            format="bpmn_xml",
            content=MOCK_BPMN_XML,
            target_notation="bpmn",
            provenance=GenerationProvenance(
                provider=self.provider_name,
                model=self.model_name,
            ),
        )


class DeterministicProcessGraphGenerationProvider:
    """Return one configured graph fixture without interpreting request text."""

    provider_name = "deterministic_process_graph_mock"

    def __init__(self, scenario: str) -> None:
        if scenario not in {"sequential", "xor"}:
            raise ValueError(f"Unknown ProcessGraph mock scenario: {scenario}")
        self.scenario = scenario
        self.model_name = f"fixed_process_graph_{scenario}_v1"

    def generate(self, request: GenerationRequest) -> GenerationSuggestion:
        del request
        return GenerationSuggestion(
            format="process_graph_json",
            graph=mock_process_graph(self.scenario),
            target_notation="bpmn",
            provenance=GenerationProvenance(provider=self.provider_name, model=self.model_name),
        )


@dataclass
class GenerationRouter:
    """Invoke generation only for a separately authorized user action."""

    provider: ProcessGenerator | None = None
    observer: Callable[[str, dict[str, Any]], None] | None = None

    def route(self, request: GenerationRequest) -> GenerationResponse:
        """Generate only after explicit user authorization, independent of candidate scores."""

        if not request.explicit_user_action:
            return GenerationResponse(
                query=request.query,
                status="generation_not_configured",
                error_code="explicit_action_required",
                fallback_reason="Generation requires an explicit user action.",
            )

        if self.provider is None:
            return GenerationResponse(
                query=request.query,
                status="generation_not_configured",
                error_code="provider_not_configured",
                fallback_reason=(
                    "No generation provider is configured."
                ),
            )

        if getattr(self.provider, 'recovery_enabled', False) and self.provider.provider_name == 'qwen':
            from app.services.qwen_recovery import recover
            return recover(self, request)

        try:
            suggestion = self.provider.generate(request)
        except QwenGenerationError as exc:
            LOG.warning("Generation provider failed code=%s", exc.code)
            return GenerationResponse(
                query=request.query,
                status="generation_failed",
                error_code=exc.code,
                fallback_reason=exc.safe_message,
            )
        except Exception as exc:  # noqa: BLE001  # never disclose upstream exception details
            LOG.warning("Generation provider failed code=provider_error type=%s", type(exc).__name__)
            return GenerationResponse(
                query=request.query,
                status="generation_failed",
                error_code="provider_error",
                fallback_reason="The generation service failed.",
            )

        if suggestion.format == "bpmn_xml" and suggestion.content is not None:
            try:
                validate_bpmn_xml(suggestion.content)
            except BpmnValidationError as exc:
                return GenerationResponse(
                    query=request.query,
                    status="generation_failed",
                    fallback_reason=f"Generated BPMN failed validation: {exc}",
                )
            suggestion = suggestion.model_copy(update={"validation_status": "passed"})
            return GenerationResponse(
                query=request.query,
                status="generated",
                model=self.provider.model_name,
                suggestion=suggestion,
                validation_status="passed",
                usage=suggestion.usage,
            )

        target_notation = resolve_target_notation(request.target_notation, request.draft)
        if suggestion.format != "process_graph_json" or suggestion.graph is None:
            return GenerationResponse(
                query=request.query,
                status="generation_failed",
                error_code="invalid_provider_output",
                fallback_reason=(
                    "Generation provider must return a ProcessGraph JSON suggestion; "
                    "arbitrary serialized process documents are rejected."
                ),
            )
        if request.target_notation == "auto" and request.draft is None:
            target_notation = suggestion.graph.notation
        if suggestion.graph.notation != target_notation:
            return GenerationResponse(
                query=request.query,
                status="generation_failed",
                error_code="notation_mismatch",
                fallback_reason=(
                    f"Generation provider returned notation {suggestion.graph.notation}; "
                    f"expected {target_notation}."
                ),
            )
        common_validation, notation_validation = validate_process_graph(suggestion.graph)
        validation_status = (
            "passed"
            if common_validation.status == "passed" and notation_validation.status == "passed"
            else "failed"
        )
        suggestion = suggestion.model_copy(
            update={
                "target_notation": target_notation,
                "common_validation": common_validation,
                "notation_validation": notation_validation,
                "validation_status": validation_status,
            }
        )
        if validation_status == "failed":
            for issue in (common_validation.issues + notation_validation.issues)[:20]:
                LOG.warning("Generated graph rejected stage=validation path=%s type=%s", (issue.path or "graph")[:160], issue.code)
            return GenerationResponse(
                query=request.query,
                status="generation_failed",
                suggestion=suggestion,
                error_code="invalid_process_graph",
                fallback_reason="Generated ProcessGraph failed validation.",
                validation_status="failed",
                usage=suggestion.usage,
            )

        try:
            bpmn_xml = convert_process_graph_to_bpmn(suggestion.graph)
            validate_bpmn_xml(bpmn_xml)
        except (ProcessGraphToBpmnError, BpmnValidationError) as exc:
            error_code = getattr(exc, "code", "invalid_bpmn_xml")
            LOG.warning(
                "Generated graph rejected stage=conversion path=%s type=%s",
                getattr(exc, "path", None) or "graph", error_code,
            )
            if isinstance(exc, ProcessGraphToBpmnError) and exc.diagnostics:
                LOG.warning("Generated graph conversion diagnostics=%s", exc.diagnostics)
            if self.observer:
                self.observer("conversion_failed", {"code": error_code, "path": getattr(exc, "path", None),
                              "diagnostics": getattr(exc, "diagnostics", {})})
            return GenerationResponse(
                query=request.query,
                status="generation_failed",
                error_code=error_code,
                suggestion=suggestion.model_copy(
                    update={"editor_representation": None}
                ),
                fallback_reason=f"Generated ProcessGraph could not be converted to BPMN ({error_code}).",
                validation_status="failed",
                usage=suggestion.usage,
            )

        suggestion = suggestion.model_copy(
            update={
                "editor_representation": ProcessRepresentation(
                    format="bpmn_xml",
                    content=bpmn_xml,
                )
            }
        )

        return GenerationResponse(
            query=request.query,
            status="generated",
            model=self.provider.model_name,
            suggestion=suggestion,
            validation_status=suggestion.validation_status,
            usage=suggestion.usage,
        )
