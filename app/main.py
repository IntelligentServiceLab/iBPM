"""FastAPI application entrypoint."""

import secrets

from fastapi import FastAPI, Header, HTTPException, Query, status

from app.auth_api import auth_boundary
from app.auth_api import router as auth_router
from app.baseline_api import router as baseline_router
from app.core.config import get_settings
from app.import_api import router as import_router
from app.schemas import (
    DotToBpmnRequest,
    DotToBpmnResponse,
    GenerationRequest,
    GenerationResponse,
    HealthResponse,
    ProcessAssistantRequest,
    ProcessAssistantResponse,
    ProcessModelDetailResponse,
    ProcessModelUploadRequest,
    ProcessModelUploadResponse,
    ProcessVersionListResponse,
    RecommendationRequest,
    RecommendationResponse,
)
from app.services.assistant import ProcessAssistantService
from app.services.auth_context import principal
from app.services.dot_to_bpmn import DotToBpmnConverter
from app.services.generation import (
    DeterministicMockGenerationProvider,
    DeterministicProcessGraphGenerationProvider,
    GenerationRouter,
)
from app.services.library_store import LibraryConflictError, LibraryNotFoundError
from app.services.process_library import (
    BpmnValidationError,
    ProcessArtifactValidationError,
    ProcessLibraryError,
    publish_process_model,
    validate_process_artifact,
)
from app.services.process_models import (
    InvalidProcessIdentityError,
    ProcessModelDetailService,
    ProcessModelEncodingError,
    ProcessModelNotFoundError,
    ProcessModelTooLargeError,
)
from app.services.qwen_generation import QwenGenerationProvider
from app.services.recommendation_provider import DeterministicMockRecommendationProvider
from app.services.recommender import RecommendationBackendError, RecommendationService

settings = get_settings()
recommendation_service = (
    DeterministicMockRecommendationProvider(
        settings.flowseek_dataset_dir,
        settings.flowseek_model_detail_max_bytes,
    )
    if settings.flowseek_recommendation_provider == "demo"
    else RecommendationService(settings)
)
def _configured_generation_provider():
    provider = (settings.generation_provider or "").strip()
    if not provider:
        return None
    if provider == "xml_mock":
        return DeterministicMockGenerationProvider()
    if provider == "process_graph_mock":
        return DeterministicProcessGraphGenerationProvider(settings.generation_mock_scenario)
    if provider == "qwen_plan":
        if not settings.qwen_plan_experimental_enabled:
            return None
        if not settings.generation_api_key or not settings.generation_endpoint or not settings.generation_model:
            return None
        from evaluation.generation.plan_provider import PlanEvaluationProvider, runtime_plan_prompt
        return PlanEvaluationProvider(
            prompt=runtime_plan_prompt(), api_key=settings.generation_api_key,
            base_url=settings.generation_endpoint, model=settings.generation_model,
            timeout_seconds=settings.generation_timeout_seconds,
            max_output_tokens=settings.generation_max_output_tokens,
            max_retries=0, recovery_enabled=False,
        )
    if provider == "qwen":
        if not settings.generation_api_key or not settings.generation_endpoint or not settings.generation_model:
            return None
        return QwenGenerationProvider(
            api_key=settings.generation_api_key,
            base_url=settings.generation_endpoint,
            model=settings.generation_model,
            timeout_seconds=settings.generation_timeout_seconds,
            max_retries=settings.generation_max_retries,
            max_output_tokens=settings.generation_max_output_tokens,
            recovery_enabled=settings.qwen_structure_recovery_enabled,
        )
    if provider == 'llama_plan':
        if not settings.llama_plan_experimental_enabled:
            return None
        from app.services.llama_identity import load_identity
        from app.services.llama_plan import LlamaPlanProvider
        return LlamaPlanProvider(endpoint=settings.llama_plan_endpoint,
            api_key=settings.llama_plan_api_key, timeout_seconds=settings.llama_plan_timeout_seconds or settings.generation_timeout_seconds,
            max_output_tokens=settings.llama_plan_max_output_tokens,
            audit_dir=settings.llama_plan_audit_dir, debug_content=settings.llama_plan_debug_content,
            retention_days=settings.llama_plan_debug_retention_days,
            expected_identity=load_identity(settings.llama_plan_identity_file),
            json_closer_repair_enabled=settings.llama_plan_json_closer_repair_enabled,
            explicit_lane_repair_enabled=settings.llama_plan_explicit_lane_repair_enabled)
    raise ValueError(f"Unknown generation provider: {provider}")


generation_router = GenerationRouter(provider=_configured_generation_provider())
assistant_service = ProcessAssistantService(
    recommender=recommendation_service,
    generation_router=generation_router,
)
process_model_detail_service = ProcessModelDetailService(
    settings.flowseek_dataset_dir,
    settings.flowseek_model_detail_max_bytes,
    settings.process_library_db_path,
)
dot_to_bpmn_converter = DotToBpmnConverter(settings.flowseek_model_detail_max_bytes)

app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Recommendation-first, generation-assisted business process discovery API.",
)
app.include_router(import_router)
app.include_router(baseline_router)
app.include_router(auth_router)


@app.middleware("http")
async def accounts_boundary(request, call_next):
    return await auth_boundary(request, call_next, settings)


@app.on_event("startup")
def _preload_catalog() -> None:
    """Warm the demo repository catalog so the first search is fast."""
    if settings.auth_mode == "session":
        return  # No unauthenticated remote warmup or global private retrieval view.
    try:
        recommendation_service.recommend("startup", 1, False)
    except Exception:  # noqa: BLE001,S110 - startup warmup is explicitly best effort
        pass


@app.get("/health", response_model=HealthResponse, tags=["system"])
def health() -> HealthResponse:
    """Liveness/readiness endpoint safe to call before models and caches exist."""

    return HealthResponse(
        status="ok" if settings.flowseek_recommendation_enabled else "degraded",
        version=settings.app_version,
        recommendation_backend=(
            "enabled" if settings.flowseek_recommendation_enabled else "disabled"
        ),
        generation_backend=(
            "disabled" if not settings.flowseek_generation_enabled
            else "configured" if generation_router.provider is not None else "not_configured"
        ),
    )


@app.post(
    "/v1/recommendations",
    response_model=RecommendationResponse,
    tags=["recommendation"],
)
def recommend(request: RecommendationRequest) -> RecommendationResponse:
    """Recommend repository processes; generation fallback is added in milestone 2."""

    try:
        results = recommendation_service.recommend(request.query, request.top_k, request.rerank)
    except RecommendationBackendError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return RecommendationResponse(query=request.query, mode="recommendation", results=results)


@app.post("/v1/generations", response_model=GenerationResponse, tags=["generation"])
def generate(request: GenerationRequest) -> GenerationResponse:
    """Apply recommendation-first routing and expose an explicit provider state."""

    response = generation_router.route(request)
    record = getattr(generation_router.provider, 'record_response', None)
    return record(response) if record else response


@app.post(
    "/v1/process-assistant",
    response_model=ProcessAssistantResponse,
    tags=["process-assistant"],
)
def assist_process(request: ProcessAssistantRequest) -> ProcessAssistantResponse:
    """Discover or modify a process through one auditable routing boundary."""

    response = assistant_service.assist(request)
    record = getattr(generation_router.provider, 'record_response', None)
    return record(response) if record else response


@app.get(
    "/v1/process-models/{process_id}",
    response_model=ProcessModelDetailResponse,
    tags=["process-library"],
)
def get_process_model(
    process_id: str,
    version_id: str | None = Query(default=None, min_length=1, max_length=200),
    snapshot_id: str | None = Query(default=None, min_length=1, max_length=200),
) -> ProcessModelDetailResponse:
    """Return one immutable repository model for lazy preview and download."""

    try:
        if principal.get() and process_id.endswith(('.gv', '.dot')) and isinstance(snapshot_id, str):
            from app.services.baseline_catalog import catalog
            if catalog(settings)[1] != snapshot_id:
                raise HTTPException(409, detail="Public example changed; refresh the recommendation")
        return ProcessModelDetailService(
            settings.flowseek_dataset_dir, settings.flowseek_model_detail_max_bytes,
            settings.process_library_db_path,
        ).get(process_id, version_id)
    except LibraryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProcessLibraryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except InvalidProcessIdentityError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ProcessModelNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ProcessModelTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)
        ) from exc
    except ProcessModelEncodingError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc


@app.get(
    "/v1/process-models/{process_id}/versions",
    response_model=ProcessVersionListResponse,
    tags=["process-library"],
)
def get_process_versions(process_id: str) -> ProcessVersionListResponse:
    """List immutable version metadata without returning source content."""
    try:
        return ProcessModelDetailService(
            settings.flowseek_dataset_dir, settings.flowseek_model_detail_max_bytes,
            settings.process_library_db_path,
        ).versions(process_id)
    except InvalidProcessIdentityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LibraryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProcessLibraryError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post(
    "/v1/conversions/dot-to-bpmn",
    response_model=DotToBpmnResponse,
    tags=["conversion"],
)
def convert_dot_to_bpmn(request: DotToBpmnRequest) -> DotToBpmnResponse:
    """Convert one bounded DOT/GV upload without persisting the source."""

    return dot_to_bpmn_converter.convert(request.filename, request.content)


@app.post(
    "/v1/process-models",
    response_model=ProcessModelUploadResponse,
    tags=["process-library"],
)
def upload_process_model(
    request: ProcessModelUploadRequest,
    upload_token: str | None = Header(default=None, alias="X-Upload-Token"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=200),
) -> ProcessModelUploadResponse:
    """Validate a notation-aware new version before the protected persistence boundary."""

    try:
        normalized_graph = validate_process_artifact(request)
        if normalized_graph is not None:
            request.normalized_graph = normalized_graph
    except (BpmnValidationError, ProcessArtifactValidationError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if not settings.process_library_upload_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Saving to the process library is currently unavailable.",
        )

    if principal.get() is not None:
        if request.library_id not in {"default", principal.get().library_id}:
            raise HTTPException(404, detail="Process library not found")
        if request.source_process_id:
            # Provenance references are authorized too; an ID cannot bypass ownership.
            try:
                if request.source_process_id.endswith(('.gv','.dot')):
                    get_process_model(request.source_process_id, None, request.source_version_id)
                else:
                    get_process_model(request.source_process_id, request.source_version_id)
            except HTTPException:
                raise HTTPException(404, detail="Source process not found") from None
    elif not settings.process_library_upload_token:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The backend upload token is not configured."
        )
    if principal.get() is None and (not upload_token or not secrets.compare_digest(
        upload_token, settings.process_library_upload_token
    )):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="The upload token is invalid.")
    try:
        return publish_process_model(request, settings.process_library_db_path, idempotency_key)
    except LibraryConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LibraryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProcessLibraryError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Could not save to the process library. Try again."
        ) from exc
