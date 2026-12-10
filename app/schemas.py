"""Public request and response schemas for the REST API."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ProcessNotation = Literal["workflow_graph", "bpmn", "petri_net", "unknown"]
TargetNotation = Literal["auto", "workflow_graph", "bpmn", "petri_net"]
CanonicalProcessFormat = Literal["dot", "bpmn_xml", "pnml", "process_graph_json"]
ProcessNodeKind = Literal[
    "start_event",
    "end_event",
    "activity",
    "and_gateway",
    "or_gateway",
    "xor_gateway",
    "sub_process",
    "place",
    "transition",
    "unknown",
]


class RecommendationRequest(BaseModel):
    """Natural-language process search request."""

    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=50)
    rerank: bool = True


class ProcessRepresentation(BaseModel):
    """Serialized process representation exchanged with the workbench."""

    format: Literal["dot", "gv", "bpmn_xml", "pnml", "process_graph_json"]
    content: str = Field(min_length=1, max_length=2_000_000)

    @field_validator("format")
    @classmethod
    def normalize_legacy_gv(cls, value: str) -> str:
        """Expose DOT as the canonical format while accepting legacy GV clients."""

        return "dot" if value == "gv" else value


class ProcessCapabilities(BaseModel):
    """Operations currently supported for one process artifact."""

    preview: bool = False
    edit: bool = False
    export: list[CanonicalProcessFormat] = Field(default_factory=list)
    visual_export: list[Literal["svg", "png"]] = Field(default_factory=list)
    source_export: list[CanonicalProcessFormat] = Field(default_factory=list)


class ProcessGraphNode(BaseModel):
    """One notation-neutral node in the ProcessGraph interchange model."""

    id: str = Field(min_length=1, max_length=200)
    kind: ProcessNodeKind
    label: str | None = Field(default=None, max_length=1000)
    attributes: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    scope_id: str | None = None
    lane_id: str | None = None


class ProcessGraphEdge(BaseModel):
    """One directed relation in the ProcessGraph interchange model."""

    id: str = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=200)
    target: str = Field(min_length=1, max_length=200)
    kind: str = Field(default="sequence", min_length=1, max_length=100)
    label: str | None = Field(default=None, max_length=1000)
    condition: str | None = Field(default=None, max_length=1000)
    is_default: bool = False


class ProcessGraphBlock(BaseModel):
    """Explicit member boundary for a paired branch or one post-test loop."""

    id: str = Field(min_length=1, max_length=200)
    kind: Literal["xor", "and", "or", "loop"]
    scope_id: str | None = None
    entry_id: str
    exit_id: str
    member_node_ids: list[str] = Field(min_length=2)
    return_edge_id: str | None = None
    exit_edge_id: str | None = None


class ProcessGraphLane(BaseModel):
    """One flat lane in the single supported pool."""

    id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=200)


class ProcessGraphGroup(BaseModel):
    """Optional sub-process or visual group in a ProcessGraph."""

    id: str = Field(min_length=1, max_length=200)
    label: str | None = Field(default=None, max_length=1000)
    node_ids: list[str] = Field(default_factory=list, max_length=10_000)


class ProcessGraphMetadata(BaseModel):
    """Traceable metadata that does not change graph semantics."""

    title: str | None = Field(default=None, max_length=200)
    source_process_id: str | None = Field(default=None, max_length=200)
    version: str | None = Field(default=None, max_length=100)
    provenance: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class ProcessGraph(BaseModel):
    """Versioned interchange representation used at generation boundaries."""

    schema_version: Literal["1.0", "1.1"] = "1.0"
    notation: ProcessNotation
    nodes: list[ProcessGraphNode] = Field(default_factory=list, max_length=10_000)
    edges: list[ProcessGraphEdge] = Field(default_factory=list, max_length=50_000)
    groups: list[ProcessGraphGroup] = Field(default_factory=list, max_length=10_000)
    blocks: list[ProcessGraphBlock] = Field(default_factory=list, max_length=10_000)
    lanes: list[ProcessGraphLane] = Field(default_factory=list, max_length=10_000)
    metadata: ProcessGraphMetadata = Field(default_factory=ProcessGraphMetadata)


class ProcessGraphValidationIssue(BaseModel):
    """One structured common or notation-specific validation failure."""

    code: str
    message: str
    path: str | None = None


class ProcessGraphValidationResult(BaseModel):
    """Validation result safe to expose to a generation or review client."""

    status: Literal["passed", "failed"]
    issues: list[ProcessGraphValidationIssue] = Field(default_factory=list)


class ProcessDraft(BaseModel):
    """Notation-aware draft wrapper used by the unified assistant."""

    notation: ProcessNotation
    representation: ProcessRepresentation
    normalized_graph: ProcessGraph | None = None


class ProcessRecommendation(BaseModel):
    """One repository model returned by recommendation."""

    process_id: str
    title: str | None = None
    version_id: str | None = None
    snapshot_id: str | None = None
    score: float = 0.0
    rank: int | None = Field(default=None, ge=1)
    provider: str | None = None
    score_semantics: str | None = None
    description: str | None = None
    source: Literal["repository", "generated"] = "repository"
    representation: ProcessRepresentation | None = None
    editor_representation: ProcessRepresentation | None = None
    editability: Literal["editable", "preview_only"] = "preview_only"
    notation: ProcessNotation = "unknown"
    notation_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    source_format: CanonicalProcessFormat | None = None
    capabilities: ProcessCapabilities = Field(default_factory=ProcessCapabilities)
    detail_url: str | None = None


class ProcessArtifact(BaseModel):
    """Notation-neutral process artifact shared by catalog and detail boundaries."""

    process_id: str
    notation: ProcessNotation
    notation_confidence: float = Field(ge=0.0, le=1.0)
    source_representation: ProcessRepresentation
    capabilities: ProcessCapabilities


class ProcessModelDetailResponse(ProcessArtifact):
    """Lazy immutable repository artifact returned for preview and download."""

    preview_representation: ProcessRepresentation | None = None
    preview_error: str | None = None
    editor_representation: ProcessRepresentation | None = None
    conversion: "DotToBpmnReport | None" = None
    checksum_sha256: str
    source_immutable: Literal[True] = True
    snapshot_id: str | None = None
    library_id: str | None = None
    version_id: str | None = None
    title: str | None = None
    description: str | None = None
    description_source: Literal["manual", "model", "import_metadata"] | None = None
    indexed: bool | None = None


class RecommendationResponse(BaseModel):
    """Recommendation result, including whether generation was used."""

    query: str
    mode: Literal["recommendation", "generation"]
    results: list[ProcessRecommendation]
    fallback_reason: str | None = None


class GenerationSessionMessage(BaseModel):
    """One bounded current-session message forwarded to a generation provider."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant", "system"]
    content: str = Field(min_length=1, max_length=4000)


class GenerationRequest(BaseModel):
    """Provider-neutral process optimization/generation request."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=4000)
    explicit_user_action: bool = False
    draft: ProcessRepresentation | ProcessDraft | None = None
    intent: Literal["discover", "modify"] = "discover"
    target_notation: TargetNotation = "auto"
    accepted_formats: list[CanonicalProcessFormat] = Field(
        default_factory=lambda: ["process_graph_json"]
    )
    selected_element_ids: list[str] = Field(default_factory=list, max_length=100)
    session_messages: list[GenerationSessionMessage] = Field(default_factory=list, max_length=100)
    candidates: list[ProcessRecommendation] = Field(default_factory=list, max_length=50)


class GenerationProvenance(BaseModel):
    """Auditable origin of a generated suggestion."""

    provider: str
    model: str
    endpoint: str | None = None


class GenerationUsage(BaseModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    latency_ms: int


class GenerationSuggestion(BaseModel):
    """A reviewable process change proposed by a generation provider."""

    format: CanonicalProcessFormat
    content: str | None = Field(default=None, min_length=1, max_length=2_000_000)
    graph: ProcessGraph | None = None
    editor_representation: ProcessRepresentation | None = None
    target_notation: ProcessNotation
    provenance: GenerationProvenance
    usage: GenerationUsage | None = None
    validation_status: Literal["not_run", "passed", "failed"] = "not_run"
    common_validation: ProcessGraphValidationResult | None = None
    notation_validation: ProcessGraphValidationResult | None = None


class GenerationRecoveryDiagnostics(BaseModel):
    request_id: str
    normalized: bool = False
    rules: list[str] = Field(default_factory=list)
    correction_requested: bool = False
    upstream_calls: int = 0
    final_stage: str = "not_run"
    error_code: str | None = None
    output_hashes: list[str] = Field(default_factory=list)
    normalized_hashes: list[str] = Field(default_factory=list)


class GenerationResponse(BaseModel):
    """Recommendation-first generation decision and reviewable suggestion."""

    recovery: GenerationRecoveryDiagnostics | None = None
    query: str
    status: Literal[
        "recommendation",
        "generated",
        "generation_not_configured",
        "generation_failed",
        "not_configured",
    ]
    model: str | None = None
    narrative: str | None = None
    suggestion: GenerationSuggestion | None = None
    recommendation: ProcessRecommendation | None = None
    fallback_reason: str | None = None
    error_code: str | None = None
    usage: GenerationUsage | None = None
    validation_status: Literal["not_run", "passed", "failed"] = "not_run"


class ProcessAssistantRequest(BaseModel):
    """Unified discovery and current-draft optimization request."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=4000)
    intent: Literal["discover", "modify"] = "discover"
    strategy: Literal["recommendation_first", "generation_only"] = "recommendation_first"
    explicit_user_action: bool = False
    draft: ProcessRepresentation | ProcessDraft | None = None
    target_notation: TargetNotation = "auto"
    accepted_formats: list[CanonicalProcessFormat] = Field(
        default_factory=lambda: ["process_graph_json"]
    )
    selected_element_ids: list[str] = Field(default_factory=list, max_length=100)
    session_messages: list[GenerationSessionMessage] = Field(default_factory=list, max_length=100)
    top_k: int = Field(default=5, ge=1, le=50)


class AssistantDecision(BaseModel):
    """Auditable reason for the assistant routing result."""

    best_score: float | None = None
    match_threshold: float | None = None
    decision_source: str | None = None
    calibration_status: str = "uncalibrated"
    acceptance_confidence: float | None = None
    requires_user_confirmation: bool = True
    fallback_reason: str | None = None


class ProcessAssistantResponse(BaseModel):
    """Unified recommendation-first or direct-generation result."""

    query: str
    status: Literal[
        "recommended",
        "low_match",
        "empty_candidates",
        "no_effective_candidate",
        "generated",
        "recommendation_unavailable",
        "generation_not_configured",
        "generation_failed",
    ]
    strategy_used: Literal["recommendation_first", "generation_only"]
    provider: str | None = None
    candidates: list[ProcessRecommendation] = Field(default_factory=list)
    suggestion: GenerationSuggestion | None = None
    decision: AssistantDecision


class DotConversionIssue(BaseModel):
    """One structured DOT conversion problem or warning."""

    code: str
    message: str
    node_id: str | None = None


class DotConversionDiagnostic(BaseModel):
    """One stable semantic or structural conversion diagnostic."""

    code: str
    severity: Literal["warning", "error"]
    message: str
    source_element_ids: list[str] = Field(default_factory=list)
    derived_element_ids: list[str] = Field(default_factory=list)


class DotToBpmnReport(BaseModel):
    """Traceability and validation result for a DOT-derived BPMN document."""

    status: Literal["passed", "failed"]
    adapter: Literal["dot_to_bpmn_v1", "dot_to_bpmn_v2"] = "dot_to_bpmn_v2"
    semantic_validation_status: Literal["passed", "passed_with_warnings", "failed"] = "passed"
    source_checksum: str
    id_mapping: dict[str, str] = Field(default_factory=dict)
    warnings: list[DotConversionIssue] = Field(default_factory=list)
    issues: list[DotConversionIssue] = Field(default_factory=list)
    diagnostics: list[DotConversionDiagnostic] = Field(default_factory=list)
    node_count: int = 0
    edge_count: int = 0


class DotToBpmnRequest(BaseModel):
    """One bounded local DOT/GV source submitted for conversion."""

    filename: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=2_000_000)


class DotToBpmnResponse(BaseModel):
    """Complete conversion result; failed responses never expose partial BPMN."""

    filename: str
    source_representation: ProcessRepresentation
    editor_representation: ProcessRepresentation | None = None
    conversion: DotToBpmnReport


class ProcessModelUploadRequest(BaseModel):
    """Validated client payload for publishing a process model."""

    format: CanonicalProcessFormat
    content: str = Field(min_length=1, max_length=2_000_000)
    notation: ProcessNotation = "bpmn"
    normalized_graph: ProcessGraph | None = None
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10_000)
    source_process_id: str | None = Field(default=None, max_length=200)
    edit_summary: str | None = Field(default=None, max_length=4_000)
    source_version_id: str | None = Field(default=None, max_length=200)
    create_new_version: Literal[True] = True
    library_id: str = Field(default="default", min_length=1, max_length=200)
    process_id: str | None = Field(default=None, min_length=1, max_length=200)
    expected_version_id: str | None = Field(default=None, min_length=1, max_length=200)


class ProcessModelUploadResponse(BaseModel):
    """Response returned after a model is published to the process library."""

    process_id: str
    status: Literal["published"]
    created_at: str
    library_id: str | None = None
    version_id: str | None = None
    checksum_sha256: str | None = None
    indexed: bool = False


class ProcessVersionMetadata(BaseModel):
    """Version history without source content or model input."""

    process_id: str
    library_id: str
    version_id: str
    parent_version_id: str | None
    title: str
    description: str
    description_source: Literal["manual", "model", "import_metadata"]
    format: CanonicalProcessFormat
    notation: ProcessNotation
    checksum_sha256: str
    created_at: str
    is_current: bool
    indexed: bool = False


class ProcessVersionListResponse(BaseModel):
    process_id: str
    versions: list[ProcessVersionMetadata]


class HealthResponse(BaseModel):
    """Service liveness/readiness information."""

    status: Literal["ok", "degraded"]
    version: str
    recommendation_backend: Literal["enabled", "disabled"]
    generation_backend: Literal["configured", "disabled", "not_configured"] = "not_configured"
