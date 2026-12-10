"""Read-only baseline browsing must not require or enable upload authority."""
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import baseline_api, import_api
from app.core.config import Settings
from app.services import baseline_catalog
from scripts.package_baseline import write_bundle
from tests.test_baseline_assets import fixture_part


@pytest.fixture
def client(tmp_path, monkeypatch):
    root = tmp_path / 'bundle'
    write_bundle(root, fixture_part(), {})
    settings = Settings(_env_file=None, flowseek_dataset_dir=str(root/'dataset'),
                        flowseek_cache_dir=str(root/'cache'), process_library_baseline_browse_enabled=True,
                        process_library_upload_enabled=False, process_library_import_enabled=False,
                        process_library_db_path=str(tmp_path/'never-created.sqlite3'))
    monkeypatch.setattr(baseline_api, 'get_settings', lambda: settings)
    monkeypatch.setattr(import_api, 'get_settings', lambda: settings)
    app = FastAPI()
    app.include_router(baseline_api.router)
    app.include_router(import_api.router)
    with TestClient(app) as http:
        yield http, settings, root
    assert not Path(settings.process_library_db_path).exists()


def test_browse_without_upload_token_and_truthful_metadata(client):
    http, _, _ = client
    cap = http.get('/v1/process-libraries/baseline/capabilities').json()
    assert cap['enabled'] and cap['counts'] == {'total': 1, 'ready': 1, 'pending': 0}
    page = http.get('/v1/process-libraries/baseline/processes').json()
    item = page['items'][0]
    assert item['version_id'] is None and item['created_at'] is None and not item['can_retry']
    assert item['source_kind'] == 'baseline'
    assert http.get('/v1/process-libraries/baseline/processes?q=absent').json()['total'] == 0
    assert http.get('/v1/process-libraries/baseline/processes?status=pending').json()['total'] == 0
    not_queued = http.get('/v1/process-libraries/baseline/processes?status=not_queued')
    assert not_queued.status_code == 200 and not_queued.json()['total'] == 0
    assert http.get('/v1/process-libraries/baseline/processes?page=2').json()['items'] == []
    assert http.get('/v1/process-libraries/baseline/processes?page_size=101').status_code == 422
    assert http.get('/v1/process-libraries/default/processes').status_code == 503
    assert http.post('/v1/process-libraries/default/imports').status_code == 503
    assert http.post('/v1/process-libraries/baseline/processes').status_code == 405


def test_detail_hash_missing_and_changed_asset(client):
    http, _, root = client
    asset = http.get('/v1/process-libraries/baseline/capabilities').json()['asset_id']
    url = '/v1/process-libraries/baseline/processes/a.gv?asset_id='
    result = http.get(url+asset)
    assert result.status_code == 200
    assert result.json()['source_representation']['content'] == fixture_part()[0]['a.gv'].decode()
    assert http.get(url+'0'*64).status_code == 409
    assert http.get('/v1/process-libraries/baseline/processes/missing.gv?asset_id='+asset).status_code == 404
    assert http.get('/v1/process-libraries/baseline/processes/..%5Ca.gv?asset_id='+asset).status_code == 404
    (root/'dataset/a.gv').write_bytes(b'digraph G { c -> d }')
    assert http.get(url+asset).status_code == 503


def test_disabled_does_not_touch_assets(client):
    http, settings, _ = client
    settings.process_library_baseline_browse_enabled = False
    settings.flowseek_dataset_dir = 'nonexistent'
    assert http.get('/v1/process-libraries/baseline/capabilities').json()['enabled'] is False
    assert http.get('/v1/process-libraries/baseline/processes').status_code == 404


def test_corrupt_cache_is_service_error(client):
    http, _, root = client
    baseline_catalog._catalog.cache_clear()
    (root/'cache/dataset/embeddings.pt').write_bytes(b'bad')
    assert http.get('/v1/process-libraries/baseline/capabilities').status_code == 503
