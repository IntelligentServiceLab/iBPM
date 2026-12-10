"""Register existing trusted Model2Text assets; never build or repair an index."""

import argparse
import json
from pathlib import Path

from app.services.cache_registry import register_legacy_cache


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--cache-dir", type=Path, required=True,
                        help="Dataset-specific directory containing embeddings.pt")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--trusted-cache", action="store_true", required=True,
                        help="Confirm the existing torch pickle is trusted")
    args = parser.parse_args()
    try:
        path = register_legacy_cache(args.dataset_dir, args.cache_dir, args.output_dir)
        report = json.loads(path.read_text(encoding="utf-8"))
        print(json.dumps({"report": str(path), "status": report["status"],
                          "asset_version": report["asset_version"], "errors": report["errors"]},
                         ensure_ascii=False))
        return 0 if report["status"] == "legacy_registered" else 1
    except (OSError, ValueError) as exc:
        print(f"Registration failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
