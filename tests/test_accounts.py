"""Cookie/CSRF, schema migration and two-user isolation with no external providers."""
import copy
import hashlib
import io
import json
import sqlite3
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.services import accounts, auth_context, library_store
from app.services.auth_schema import AUTH_COLUMNS
from app.services.baseline_assets import CONFIG
from scripts.manage_accounts import initialize
from scripts.package_baseline import write_bundle
from tests.test_process_library import BPMN, DOT

PASSWORD = 'FlowSeek2026'
ORIGIN = 'http://testserver'


@pytest.fixture
def environment(tmp_path, monkeypatch):
    from app import auth_api, baseline_api, import_api
    from app import main as api
    from app.core import config
    database = tmp_path/'shared.sqlite3'
    initialize(database)
    root = tmp_path/'public'
    write_bundle(root, ({'public.gv': DOT.encode()}, {'public.gv': 'public example'},
        {**CONFIG, 'ids': ['public.gv'], 'texts': ['public example'], 'dense_embeddings': np.ones((1,3072),dtype=np.float32)},
        {'public.gv': {'input_group': 'approved'}}), {})
    settings = config.Settings(_env_file=None, auth_mode='session', process_library_db_path=str(database),
        auth_allowed_origins=ORIGIN, flowseek_dataset_dir=str(root/'dataset'), flowseek_cache_dir=str(root/'cache'),
        process_library_baseline_browse_enabled=True, process_library_upload_enabled=True, process_library_import_enabled=True,
        flowseek_recommendation_provider='demo', generation_provider='',
        public_baseline_manifest_sha256=hashlib.sha256((root/'manifest.json').read_bytes()).hexdigest())
    monkeypatch.setattr(api, 'settings', settings)
    for module in (config, auth_api, import_api, baseline_api):
        monkeypatch.setattr(module, 'get_settings', lambda: settings)
    with TestClient(api.app) as a, TestClient(api.app) as b:
        principals = []
        for client, name in ((a,'alice'), (b,'bob')):
            client.headers['Origin'] = ORIGIN
            result = client.post('/v1/auth/register', json={'username': name, 'password': PASSWORD, 'confirm_password': PASSWORD})
            assert result.status_code == 201, result.text
            result = client.post('/v1/auth/login', json={'username': name, 'password': PASSWORD})
            assert result.status_code == 200, result.text
            client.headers['X-CSRF-Token'] = result.json()['csrf_token']
            principals.append(accounts.authenticate(str(database), client.cookies.get('flowseek_session')))
        yield a, b, settings, principals, root, api


def publish(client, **extra):
    return client.post('/v1/process-models', json={'format':'bpmn_xml','notation':'bpmn','title':'Private approval',
        'content':BPMN,'description':'My manual description','create_new_version':True, **extra}, headers={'Idempotency-Key':'same-key'})


def test_sessions_csrf_logout_and_token_cannot_bypass(environment):
    a, _, s, _, _, api = environment
    cookie = a.cookies.get('flowseek_session')
    assert a.get('/v1/auth/session').json()['user']['username'] == 'alice'
    with sqlite3.connect(s.process_library_db_path) as c:
        assert c.execute('SELECT COUNT(*) FROM auth_sessions WHERE token_hash=?',(cookie,)).fetchone()[0] == 0
        assert c.execute("SELECT password_hash FROM users WHERE username='alice'").fetchone()[0].startswith('$argon2id$v=19$m=65536,t=3,p=1$')
    assert a.post('/v1/process-models',json={},headers={'X-CSRF-Token':'wrong'}).status_code == 403
    assert a.post('/v1/auth/logout',headers={'Origin':'https://evil.example'}).status_code == 403
    assert a.post('/v1/auth/logout').status_code == 200
    a.cookies.set('flowseek_session',cookie)
    assert a.get('/v1/process-libraries/default/processes').status_code == 401
    with TestClient(api.app) as anonymous:
        assert anonymous.get('/v1/process-libraries/default/processes',headers={'X-Upload-Token':'anything'}).status_code == 401


def test_personal_library_without_import_worker(environment):
    a, b, settings, *_ = environment
    settings.process_library_import_enabled = False
    assert a.get('/v1/auth/session').json()['user']['imports_enabled'] is False
    saved = publish(a).json()
    base = '/v1/process-libraries/default'
    listing = a.get(base + '/processes?q=Private').json()
    assert listing['total'] == 1 and not listing['items'][0]['indexed']
    assert listing['items'][0]['description'] == 'My manual description'
    detail = f"{base}/processes/{saved['process_id']}/versions/{saved['version_id']}"
    assert a.get(detail).status_code == 200
    assert b.get(detail).status_code == b.delete(detail).status_code == 404
    assert a.post(detail + '/retry').status_code == 503
    assert a.post(base + '/imports', content=b'zip').status_code == 503
    assert a.get('/v1/process-libraries/imports').status_code == 503
    assert a.delete(detail).status_code == 200
    assert a.get(base + '/processes').json()['total'] == 0


def test_personal_process_description_can_be_omitted(environment):
    a, b, *_ = environment
    result = a.post('/v1/process-models', json={
        'format': 'bpmn_xml', 'title': 'Without description', 'content': BPMN,
    })
    assert result.status_code == 200, result.text
    item = result.json()
    listing = '/v1/process-libraries/default/processes'
    assert a.get(listing).json()['items'][0]['description'] == ''
    assert b.get(listing).json()['total'] == 0
    detail = f"{listing}/{item['process_id']}/versions/{item['version_id']}"
    assert a.get(detail).status_code == 200


def test_private_publish_idempotency_details_and_public_copy(environment):
    a, b, s, users, root, _ = environment
    first, second = publish(a), publish(b)
    assert first.status_code == second.status_code == 200, (first.text,second.text)
    first, second = first.json(), second.json()
    assert first['process_id'] != second['process_id'] and first['version_id'] != second['version_id']
    assert first['library_id'] == users[0].library_id
    assert publish(a).json() == first
    for client, other in ((a,second), (b,first)):
        assert client.get(f"/v1/process-models/{other['process_id']}").status_code == 404
        assert client.get(f"/v1/process-models/{other['process_id']}/versions").status_code == 404
        assert client.get(f"/v1/process-libraries/default/processes/{other['process_id']}/versions/{other['version_id']}").status_code == 404
        assert publish(client,process_id=other['process_id'],expected_version_id=other['version_id']).status_code == 404
        listing = client.get('/v1/process-libraries/default/processes').json()
        assert listing['total'] == 1 and listing['items'][0]['process_id'] != other['process_id']
    before = (root/'dataset/public.gv').read_bytes()
    assert a.get('/v1/process-libraries/baseline/processes').json()['total'] == 1
    assert a.get('/v1/process-models/public.gv').status_code == 200
    saved = a.post('/v1/process-models',json={'format':'bpmn_xml','notation':'bpmn','title':'Public copy','content':BPMN,
        'description':'My edited copy','create_new_version':True,'source_process_id':'public.gv'})
    assert saved.status_code == 200, saved.text
    assert b.get('/v1/process-models/'+saved.json()['process_id']).status_code == 404
    assert (root/'dataset/public.gv').read_bytes() == before
    assert publish(a,source_process_id=second['process_id']).status_code == 404
    s.public_baseline_manifest_sha256 = '0'*64
    assert a.get('/v1/process-libraries/baseline/processes').status_code == 503


def test_zip_same_content_independent_jobs_worker_and_idor(environment):
    from app.services.import_worker import process_once
    a,b,s,users,_,_ = environment
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w') as z: z.writestr('same.gv',DOT)
    jobs=[]
    for client in (a,b):
        result=client.post('/v1/process-libraries/default/imports',content=stream.getvalue(),
            headers={'Content-Type':'application/zip','X-Import-Source':'same-source','X-Archive-Name':'same.zip'})
        assert result.status_code == 202, result.text
        jobs.append(result.json()['import_job_id'])
    # Browser sessions are not needed by the independent worker.
    assert process_once(s,isolate=False) and process_once(s,isolate=False)
    results=[]
    for client,own,other in ((a,jobs[0],jobs[1]),(b,jobs[1],jobs[0])):
        assert client.get('/v1/process-libraries/imports').json()['total']==1
        assert client.get('/v1/process-libraries/imports/'+other).status_code==404
        assert client.get('/v1/process-libraries/imports/'+other+'/items').status_code==404
        assert client.post('/v1/process-libraries/imports/'+other+'/items/guessed/retry').status_code==404
        items=client.get('/v1/process-libraries/imports/'+own+'/items').json()['items']
        assert items[0]['status']=='awaiting_description'
        results.append(items[0])
    assert results[0]['process_id'] != results[1]['process_id']
    assert results[0]['version_id'] != results[1]['version_id']
    with sqlite3.connect(s.process_library_db_path) as c:
        assert c.execute('SELECT COUNT(*) FROM import_payloads').fetchone()[0]==1
        assert {r[0] for r in c.execute('SELECT actor FROM import_jobs')}=={u.user_id for u in users}


def test_registration_validation_rate_expiry_and_cookie(environment):
    a,_,s,users,_,_ = environment
    duplicate=a.post('/v1/auth/register',json={'username':'ALICE','password':PASSWORD,'confirm_password':PASSWORD})
    assert duplicate.status_code==409
    assert a.post('/v1/auth/register',json={'username':'other','password':PASSWORD,'confirm_password':'mismatch'}).status_code==400
    for _ in range(5):
        assert a.post('/v1/auth/login',json={'username':'alice','password':'incorrect-password'}).status_code==401
    assert a.post('/v1/auth/login',json={'username':'alice','password':PASSWORD}).status_code==429
    with sqlite3.connect(s.process_library_db_path) as c:
        c.execute('UPDATE auth_sessions SET expires_at=? WHERE user_id=?',(time.time()-1,users[0].user_id))
    assert a.get('/v1/auth/session').status_code==401


def test_registration_password_bounds_and_existing_long_password(environment):
    a, _, settings, *_ = environment
    for length, status in [(7, 400), (13, 400), (8, 201)]:
        password = 'a' * length
        response = a.post('/v1/auth/register', json={
            'username': f'length_{length}', 'password': password, 'confirm_password': password,
        })
        assert response.status_code == status, response.text
    assert a.post('/v1/auth/login', json={'username': 'length_8', 'password': 'a' * 8}).status_code == 200
    previous_password = 'Existing-long-password'
    accounts.register(settings.process_library_db_path, 'legacy', previous_password, '127.0.0.1')
    assert a.post('/v1/auth/login', json={'username': 'legacy', 'password': previous_password}).status_code == 200


def test_missing_auth_database_does_not_create_file(tmp_path):
    missing=tmp_path/'missing.sqlite3'
    with pytest.raises(library_store.ProcessLibraryError):
        accounts.register(str(missing),'alice',PASSWORD,'127.0.0.1')
    assert not missing.exists()


def test_schema3_upgrade_preserves_data_and_quarantines_history(tmp_path):
    from tests.test_process_library import request
    database=tmp_path/'history.sqlite3'
    published=library_store.publish_version(request(),str(database))
    before=library_store.read_version(str(database),published.process_id)
    with sqlite3.connect(database) as c:
        for name in AUTH_COLUMNS: c.execute('DROP TABLE '+name)
        c.execute('PRAGMA user_version=3')
    result=library_store.migrate_library(str(database))
    assert result['from_version']==3 and Path(result['backup']).exists()
    assert library_store.read_version(str(database),published.process_id)==before
    assert library_store.migrate_library(str(database))['status']=='already_current'
    with sqlite3.connect(database) as c:
        assert c.execute('SELECT COUNT(*) FROM library_owners').fetchone()[0]==0
        assert c.execute('PRAGMA user_version').fetchone()[0]==4


def test_snapshot_authorization_before_search_and_independent_pointers(environment):
    from app.services.authorized_retrieval import authorized_view
    from app.services.library_pipeline import (
        _publish,
        activate_snapshot,
        active_snapshot,
        embedding_space,
    )
    from model2text.retriever import SemanticRetriever
    a,b,s,users,_,_=environment
    entries=[publish(a).json(),publish(b).json()]
    space=embedding_space(s)
    pointers=[]
    for user,entry in zip(users,entries):
        with library_store._connect(s.process_library_db_path,write=True) as c:
            d=library_store._id('description')
            text=user.username+' secret process'
            c.execute('INSERT INTO descriptions VALUES (?,?,?,?,?,?,?,?)',(d,entry['version_id'],text,library_store.content_hash(text),'model','input','{}',library_store._now()))
            c.execute('INSERT INTO library_vectors VALUES (?,?,?,?)',(entry['version_id'],d,space,json.dumps([10.0 if user.username == 'bob' else 1.0]*3072)))
            _publish(c,user.library_id,space)
        pointers.append(active_snapshot(s.process_library_db_path,space,user.library_id)['snapshot_id'])
    base=SemanticRetriever(client=object())
    assert base.load_index(str(Path(s.flowseek_cache_dir)/'dataset/embeddings.pt'))
    base.client = SimpleNamespace(embeddings=SimpleNamespace(create=lambda **_: SimpleNamespace(data=[
        SimpleNamespace(embedding=[1/np.sqrt(3072)]*3072)])))
    unfiltered = copy.copy(base)
    unfiltered.corpus_ids = ['public.gv'] + [e['process_id'] for e in entries]
    unfiltered.corpus_texts = ['public example', 'alice secret process', 'bob secret process']
    unfiltered.corpus_dense_embeddings = np.asarray([[1.0]*3072,[1.0]*3072,[10.0]*3072],dtype=np.float32)
    unfiltered._build_bm25_index(unfiltered.corpus_texts)
    assert unfiltered.search('bob secret process',top_k=1)[0]['process_id'] == entries[1]['process_id']
    for index,user in enumerate(users):
        marker=auth_context.principal.set(user)
        try:
            view,pinned=authorized_view(base,s)
            assert view.corpus_ids==['public.gv',entries[index]['process_id']]
            assert entries[1-index]['process_id'] not in view.corpus_ids
            assert view.bm25.corpus_size==2
            assert view.corpus_dense_embeddings.shape==(2,3072)
            assert pinned[entries[index]['process_id']]['snapshot_id']==pointers[index]
            if index == 0:
                assert view.search('bob secret process',top_k=1)[0]['process_id'] != entries[1]['process_id']
            with pytest.raises(library_store.LibraryNotFoundError): activate_snapshot(s.process_library_db_path,pointers[1-index],space)
        finally: auth_context.principal.reset(marker)
    assert base.corpus_ids==['public.gv']
    assert active_snapshot(s.process_library_db_path,space,users[1].library_id)['snapshot_id']==pointers[1]


def test_migration_failure_rolls_back_and_backup_is_restorable(tmp_path, monkeypatch):
    database=tmp_path/'history.sqlite3'
    initialize(database)
    with sqlite3.connect(database) as c:
        for name in AUTH_COLUMNS: c.execute('DROP TABLE '+name)
        c.execute('PRAGMA user_version=3')
    backup=tmp_path/'backup.sqlite3'
    def fail(c):
        c.execute('CREATE TABLE partial_auth (id TEXT)')
        raise RuntimeError('simulated upgrade failure')
    monkeypatch.setattr(library_store,'upgrade_auth',fail)
    with pytest.raises(RuntimeError,match='simulated'):
        library_store.migrate_library(str(database),str(backup))
    for path in (database,backup):
        with sqlite3.connect(path) as c:
            assert c.execute('PRAGMA user_version').fetchone()[0]==3
            assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='partial_auth'").fetchone()


def test_cookie_attributes_and_registration_origins(environment):
    a,_,s,_,_,_=environment
    assert a.post('/v1/auth/register',json={'username':'evil','password':PASSWORD,'confirm_password':PASSWORD},
        headers={'Origin':'https://untrusted.example'}).status_code==403
    assert a.post('/v1/auth/login',content='username=alice',headers={'Content-Type':'application/x-www-form-urlencoded'}).status_code==415
    result=a.post('/v1/auth/login',json={'username':'alice','password':PASSWORD})
    assert result.status_code==200
    header=result.headers['set-cookie'].lower()
    assert 'httponly' in header and 'samesite=lax' in header and 'path=/' in header
    s.auth_cookie_secure=True
    result=a.post('/v1/auth/login',json={'username':'alice','password':PASSWORD})
    assert 'secure' in result.headers['set-cookie'].lower()
