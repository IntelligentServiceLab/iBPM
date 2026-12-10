"""One current version per process, with processing and active-index status."""
from app.services.auth_context import library_id as scoped_library
from app.services.library_pipeline import indexed_versions, require_pipeline
from app.services.library_store import LibraryNotFoundError, _connect, _require_current


def query_processes(settings, query="", status="", page=1, page_size=20):
    try:
        ready = indexed_versions(settings.process_library_db_path)
        with _connect(settings.process_library_db_path) as connection:
            _require_current(connection)
            rows = connection.execute("SELECT p.process_id,p.library_id,v.version_id,v.title,v.created_at,a.format,d.content AS description "
                "FROM processes p JOIN process_versions v ON v.version_id=p.current_version_id "
                "JOIN artifacts a ON a.version_id=v.version_id AND a.role='source' "
                "LEFT JOIN descriptions d ON d.version_id=v.version_id AND d.source_type IN ('manual','import_metadata') "
                "WHERE p.library_id=? ORDER BY v.created_at DESC,v.version_id DESC", (scoped_library() or "default",)).fetchall()
            pipeline = connection.execute("PRAGMA user_version").fetchone()[0] >= 3
            items = []
            for row in rows:
                item = dict(row)
                task = connection.execute("SELECT * FROM library_tasks WHERE version_id=?", (row["version_id"],)).fetchone() if pipeline else None
                imported = connection.execute("SELECT status,error_code FROM import_items WHERE version_id=? ORDER BY updated_at DESC LIMIT 1",
                    (row["version_id"],)).fetchone()
                state = task["status"] if task else imported["status"] if imported else "not_queued"
                item.update(processing_status=state, index_status="ready" if row["version_id"] in ready else "pending",
                    indexed=row["version_id"] in ready,
                    error_code=task["error_code"] if task else imported["error_code"] if imported else None,
                    can_retry=bool(settings.process_library_import_enabled and task and task["status"] == "failed" and task["attempts"] < settings.process_library_import_max_attempts))
                items.append(item)
            counts = {"total": len(items), "ready": sum(i["indexed"] for i in items)}
            counts["pending"] = counts["total"] - counts["ready"]
            filtered = [i for i in items if query.casefold() in (i["title"] + " " + i["process_id"]).casefold()
                and (not status or (status == "ready" and i["indexed"]) or
                     (status == "pending" and not i["indexed"] and i["processing_status"] not in {"failed", "unsupported"}) or
                     (status == "not_queued" and not i["indexed"] and i["processing_status"] == "not_queued") or
                     (status == "issues" and i["processing_status"] in {"failed", "unsupported"}))]
            return {"items": filtered[(page - 1) * page_size:page * page_size], "total": len(filtered),
                "counts": counts, "page": page, "page_size": page_size}
    except LibraryNotFoundError:
        return {"items": [], "total": 0, "counts": {"total": 0, "ready": 0, "pending": 0}, "page": page, "page_size": page_size}


def retry_version(settings, process_id, version_id):
    from app.services.library_pipeline import retry_stage
    with _connect(settings.process_library_db_path) as connection:
        require_pipeline(connection)
        if not connection.execute("SELECT 1 FROM process_versions v JOIN processes p ON p.process_id=v.process_id "
            "WHERE p.library_id=? AND v.process_id=? AND v.version_id=?", (scoped_library() or "default", process_id, version_id)).fetchone():
            raise LibraryNotFoundError("Process version not found")
    return retry_stage(settings, version_id)
