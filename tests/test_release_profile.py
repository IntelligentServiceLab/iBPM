"""Offline release checks using the distributed synthetic archive."""
from pathlib import Path

from tests.test_accounts import environment as environment
from tests.test_library_pipeline import run_pipeline
from tests.test_process_imports import drain


def test_shipped_zip_reaches_private_index(environment):
    from app.services import auth_context
    from app.services.library_pipeline import active_snapshot, embedding_space

    a, b, settings, users, *_ = environment
    settings.process_library_index_enabled = True
    payload = Path("examples/processes.zip").read_bytes()
    response = a.post("/v1/process-libraries/default/imports", content=payload, headers={
        "Content-Type": "application/zip", "X-Archive-Name": "processes.zip",
        "X-Import-Source": "release-samples",
    })
    assert response.status_code == 202, response.text
    drain(settings)
    assert run_pipeline(settings) == 4

    page = a.get("/v1/process-libraries/default/processes").json()
    assert page["counts"]["ready"] == page["total"] == 2
    assert b.get("/v1/process-libraries/default/processes").json()["total"] == 0
    token = auth_context.principal.set(users[0])
    try:
        snapshot = active_snapshot(settings.process_library_db_path, embedding_space(settings))
        assert {row["process_id"] for row in snapshot["rows"]} == {item["process_id"] for item in page["items"]}
    finally:
        auth_context.principal.reset(token)


def test_llama_provider_is_configurable_without_network(monkeypatch):
    from app import main
    from app.services.llama_plan import LlamaPlanProvider

    monkeypatch.setattr(main.settings, "generation_provider", "llama_plan")
    monkeypatch.setattr(main.settings, "llama_plan_experimental_enabled", False)
    assert main._configured_generation_provider() is None
    monkeypatch.setattr(main.settings, "llama_plan_experimental_enabled", True)
    assert isinstance(main._configured_generation_provider(), LlamaPlanProvider)
