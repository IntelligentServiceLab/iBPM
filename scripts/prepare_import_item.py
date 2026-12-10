"""Private isolated conversion child: JSON on stdout, no business text in errors."""

import json
import sys

from app.services.import_resources import peak_working_set_bytes
from app.services.import_worker import prepare_source

if __name__ == "__main__":
    raw = sys.stdin.buffer.read(2_000_001)
    if len(raw) > 2_000_000:
        raise SystemExit(1)
    result = prepare_source(raw, sys.argv[1])
    result["conversion_peak_working_set_bytes"] = peak_working_set_bytes()
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
