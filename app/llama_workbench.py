"""Standalone experimental UI/API; no recommendation mocks or production startup."""
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response
from fastapi.staticfiles import StaticFiles

from app.schemas import GenerationRequest, GenerationResponse, ProcessAssistantRequest, ProcessAssistantResponse, DotToBpmnRequest, DotToBpmnResponse
from app.services.assistant import ProcessAssistantService
from app.services.dot_to_bpmn import DotToBpmnConverter
from app.services.generation import GenerationRouter
from app.services.recommender import RecommendationBackendError


class NoRecommendations:
    provider_name = 'experimental_generation_only'

    def recommend(self, *args, **kwargs):
        raise RecommendationBackendError('This standalone experiment does not load recommendations. Select Generation mode.')

    def classify(self, *args, **kwargs):
        raise RecommendationBackendError('Recommendations are not loaded in this experiment.')


def create_app(provider, static_dir=None):
    app = FastAPI(title='iBPM experimental model workbench')
    router = GenerationRouter(provider=provider)
    assistant = ProcessAssistantService(recommender=NoRecommendations(), generation_router=router)
    converter = DotToBpmnConverter(2_000_000)

    def finalize(result, response):
        state = getattr(provider, '_case', None)
        request_id = (state.get() or {}).get('request_id') if state else None
        if request_id:
            response.headers['X-FlowSeek-Request-ID'] = request_id
        record = getattr(provider, 'record_response', None)
        return record(result) if record else result

    @app.get('/api/health')
    def health():
        return {'status': 'configured', 'experimental': True, 'model': provider.model_name,
                'provider': provider.provider_name, 'recommendation_loaded': False,
                'max_output_tokens': getattr(provider, 'max_output_tokens', None)}

    @app.post('/api/v1/generations', response_model=GenerationResponse)
    def generate(request: GenerationRequest, response: Response):
        return finalize(router.route(request), response)

    @app.post('/api/v1/process-assistant', response_model=ProcessAssistantResponse)
    def assist(request: ProcessAssistantRequest, response: Response):
        return finalize(assistant.assist(request), response)

    @app.post('/api/v1/conversions/dot-to-bpmn', response_model=DotToBpmnResponse)
    def convert(request: DotToBpmnRequest):
        return converter.convert(request.filename, request.content)

    @app.post('/api/v1/process-models')
    def publishing_disabled():
        raise HTTPException(403, 'Publishing is disabled in this standalone experiment; export the canvas locally.')

    if static_dir is not None:
        directory = Path(static_dir)
        if not (directory / 'index.html').is_file():
            raise RuntimeError('Prebuilt iBPM UI not found')
        app.mount('/', StaticFiles(directory=directory, html=True), name='workbench')
    return app
