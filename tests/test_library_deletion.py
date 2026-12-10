"""Owner deletion, index removal, receipt history and worker fencing; offline only."""
import sqlite3

import pytest

from app.core.config import Settings
from app.services import accounts
from app.services.auth_context import Principal, principal
from app.services.library_catalog import query_processes
from app.services.library_deletion import delete_process
from app.services.library_pipeline import active_snapshot, activate_snapshot, process_stage_once
from app.services.library_store import LibraryConflictError, LibraryNotFoundError, ProcessLibraryError, read_version
from app.services.process_imports import query_items, query_jobs
from scripts.manage_accounts import initialize
from tests.test_process_imports import receive, drain
from tests.test_process_library import DOT
from tests.test_library_pipeline import FixedGenerator, factory, run_pipeline


@pytest.fixture
def owned(tmp_path):
    db = tmp_path / 'library.sqlite3'
    initialize(db)
    users = []
    for name in ['alice', 'bob']:
        user = accounts.register(str(db), name, 'test-password-2026', 'test')
        with sqlite3.connect(db) as c:
            library = c.execute('SELECT library_id FROM library_owners WHERE user_id=?', (user['user_id'],)).fetchone()[0]
        users.append(Principal(user['user_id'], name, library))
    settings = Settings(_env_file=None, auth_mode='session', process_library_db_path=str(db),
        process_library_upload_enabled=True, process_library_import_enabled=True,
        process_library_index_enabled=True, openai_api_key=None, deepseek_api_key=None)
    marker = principal.set(users[0])
    try:
        yield settings, users
    finally:
        principal.reset(marker)


def test_deleted_process_leaves_list_details_and_recommendation_but_preserves_other_process(owned):
    s, _ = owned
    job = receive(s, {'a.gv': DOT, 'b.gv': DOT.replace('Approve', 'Review')})
    drain(s)
    run_pipeline(s)
    before = active_snapshot(s.process_library_db_path)
    target = query_processes(s)['items'][0]
    result = delete_process(s, target['process_id'], target['version_id'])
    assert result['status'] == 'deleted'
    assert query_processes(s)['total'] == 1
    after = active_snapshot(s.process_library_db_path)
    assert len(after['rows']) == 1
    assert target['process_id'] not in {r['process_id'] for r in after['rows']}
    with pytest.raises(LibraryNotFoundError):
        read_version(s.process_library_db_path, target['process_id'], target['version_id'])
    with pytest.raises(ProcessLibraryError):
        activate_snapshot(s.process_library_db_path, before['snapshot_id'], before['space'])
    summary = query_jobs(s, job)
    assert summary['indexed'] == 1 and not summary['polling_required']
    assert summary['completed'] == 2
    assert any(i['status'] == 'deleted' for i in query_items(s, job)['items'])
    assert run_pipeline(s) == 0
    with sqlite3.connect(s.process_library_db_path) as c:
        assert c.execute('PRAGMA foreign_key_check').fetchall() == []


def test_only_owner_can_delete_and_stale_version_cannot_delete(owned):
    s, users = owned
    receive(s, {'a.gv': DOT}); drain(s)
    item = query_processes(s)['items'][0]
    with pytest.raises(LibraryConflictError):
        delete_process(s, item['process_id'], 'stale-version')
    token = principal.set(users[1])
    try:
        with pytest.raises(LibraryNotFoundError):
            delete_process(s, item['process_id'], item['version_id'])
        with pytest.raises(LibraryNotFoundError):
            delete_process(s, 'public.gv', 'public-version')
    finally:
        principal.reset(token)
    assert query_processes(s)['total'] == 1


def test_deleting_during_description_fences_worker_and_reupload_creates_new_process(owned):
    s, _ = owned
    receive(s, {'a.gv': DOT}); drain(s)
    item = query_processes(s)['items'][0]
    class DeleteDuringGeneration(FixedGenerator):
        def generate_narrative(self, dot):
            delete_process(s, item['process_id'], item['version_id'])
            return super().generate_narrative(dot)
    assert process_stage_once(s, DeleteDuringGeneration(), factory([]))
    assert query_processes(s)['total'] == 0
    assert active_snapshot(s.process_library_db_path) is None
    assert run_pipeline(s) == 0
    receive(s, {'a.gv': DOT}); drain(s)
    newer = query_processes(s)['items'][0]
    assert newer['process_id'] != item['process_id']
    run_pipeline(s)
    delete_process(s, newer['process_id'], newer['version_id'])
    assert active_snapshot(s.process_library_db_path) is None


def test_delete_route_refuses_shared_token_without_account(owned):
    from app.import_api import remove_process
    from fastapi import HTTPException
    s, _ = owned
    token = principal.set(None)
    try:
        with pytest.raises(HTTPException) as caught:
            remove_process('process', 'version', s)
        assert caught.value.status_code == 401
    finally:
        principal.reset(token)


