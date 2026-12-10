"""Run persistent conversion work and explicitly enabled Model2Text/index stages."""

import argparse
import json
import os
import signal
import threading
import time
from pathlib import Path

from app.core.config import Settings
from app.services.import_resources import peak_working_set_bytes
from app.services.import_worker import WORKER_METRICS, process_once
from app.services.library_store import LibraryNotFoundError, ProcessLibraryError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", help="Use the same SQLite path as the API")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--drain", action="store_true", help="Exit when no immediately eligible task remains")
    parser.add_argument("--pipeline", action="store_true", help="Compatibility flag; indexing runs automatically when PROCESS_LIBRARY_INDEX_ENABLED=true")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--metrics", type=Path, help="Optional operator-selected JSON resource report")
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(os.getenv('FLOWSEEK_ENV_FILE', '.env'), override=False)
    settings = Settings()
    if args.pipeline and not settings.process_library_index_enabled:
        parser.error("--pipeline requires PROCESS_LIBRARY_INDEX_ENABLED=true")
    from app.services.library_pipeline import LocalDescriptionGenerator, process_stage_once, remote_retriever
    pipeline_enabled = settings.process_library_index_enabled
    generator = LocalDescriptionGenerator()
    if args.database:
        settings.process_library_db_path = args.database
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    processed = 0
    started = time.monotonic()
    while not stop.is_set():
        try:
            worked = process_once(settings)
            if not worked and pipeline_enabled:
                worked = process_stage_once(settings, generator, lambda: remote_retriever(settings))
        except LibraryNotFoundError:
            print("Import database is absent; receive a ZIP before starting the worker.")
            return 1
        except ProcessLibraryError:
            print("Import storage is unavailable or requires migration; no source content logged.")
            return 1
        if worked:
            processed += 1
            print(f"Processed stage {processed}; pipeline={'enabled' if pipeline_enabled else 'disabled'}.", flush=True)
        if args.once or (args.drain and not worked) or (args.limit and processed >= args.limit):
            break
        if not worked:
            stop.wait(2)
    if args.metrics:
        args.metrics.parent.mkdir(parents=True, exist_ok=True)
        args.metrics.write_text(json.dumps({**WORKER_METRICS, "processed": processed,
            "elapsed_seconds": time.monotonic() - started,
            "worker_peak_working_set_bytes": peak_working_set_bytes(), "model_calls": None if pipeline_enabled else 0,
        }, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
