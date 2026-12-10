"""Owner-only logical deletion; keep immutable source/history for audit."""
import time

from app.services.auth_context import principal
from app.services.library_store import (
    LibraryConflictError, LibraryNotFoundError, ProcessLibraryError,
    _connect, _now, _require_current, content_hash,
)


def delete_process(settings, process_id, version_id):
    user = principal.get()
    if user is None:
        raise LibraryNotFoundError('Process not found')
    with _connect(settings.process_library_db_path, write=True) as c:
        _require_current(c)
        row = c.execute('SELECT p.current_version_id FROM processes p JOIN library_owners o '
            'ON o.library_id=p.library_id WHERE p.process_id=? AND p.library_id=? AND o.user_id=?',
            (process_id, user.library_id, user.user_id)).fetchone()
        if row is None:
            raise LibraryNotFoundError('Process not found')
        if row['current_version_id'] != version_id:
            raise LibraryConflictError('This process changed. Refresh the list before deleting it.')
        # An unowned archive cannot be browsed, indexed or published to by any account.
        archive = 'deleted_' + content_hash(user.library_id)[:32]
        if c.execute('SELECT 1 FROM library_owners WHERE library_id=?', (archive,)).fetchone():
            raise ProcessLibraryError('Deletion archive is unavailable')
        c.execute('INSERT OR IGNORE INTO libraries VALUES (?,?,?)', (archive, 'Deleted processes', _now()))
        c.execute('UPDATE processes SET library_id=? WHERE process_id=?', (archive, process_id))
        c.execute("INSERT OR IGNORE INTO library_tasks(version_id,status,updated_at) "
                  "SELECT version_id,'deleted',? FROM process_versions WHERE process_id=?", (time.time(), process_id))
        c.execute("UPDATE library_tasks SET status='deleted',lease_token=NULL,lease_until=NULL,"
                  'error_code=NULL,updated_at=? WHERE version_id IN '
                  '(SELECT version_id FROM process_versions WHERE process_id=?)', (time.time(), process_id))
        # Fence both old and currently converting receipts of the same uploaded source.
        mappings = c.execute('SELECT source_namespace,relative_path FROM import_sources '
                             'WHERE process_id=? AND library_id=?', (process_id, user.library_id)).fetchall()
        update = ("UPDATE import_items SET status='deleted',retryable=0,lease_token=NULL,lease_until=NULL,"
                  "error_code=NULL,error_message=NULL,updated_at=? WHERE ")
        c.execute(update + 'process_id=?', (time.time(), process_id))
        for mapping in mappings:
            c.execute(update + 'lower(relative_path)=? AND job_id IN '
                '(SELECT job_id FROM import_jobs WHERE library_id=? AND source_namespace=?)',
                (time.time(), mapping['relative_path'], user.library_id, mapping['source_namespace']))
        c.execute('DELETE FROM import_sources WHERE process_id=? AND library_id=?', (process_id, user.library_id))
        active = c.execute('SELECT s.space FROM library_active a JOIN library_snapshots s '
                           'ON s.snapshot_id=a.snapshot_id WHERE a.library_id=?', (user.library_id,)).fetchone()
        if active:
            c.execute('DELETE FROM library_active WHERE library_id=?', (user.library_id,))
            remaining = c.execute('SELECT 1 FROM library_vectors e JOIN process_versions v ON v.version_id=e.version_id '
                'JOIN processes p ON p.process_id=v.process_id WHERE p.library_id=? AND e.space=? LIMIT 1',
                (user.library_id, active['space'])).fetchone()
            if remaining:
                from app.services.library_pipeline import _publish
                _publish(c, user.library_id, active['space'])
    return {'status': 'deleted', 'process_id': process_id}
