"""Explicitly back up and migrate a recognized legacy process library."""

import argparse
import json

from app.services.library_store import ProcessLibraryError, migrate_library


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--backup", help="New backup file; never overwritten")
    args = parser.parse_args()
    try:
        print(json.dumps(migrate_library(args.database, args.backup), ensure_ascii=False))
        return 0
    except (ProcessLibraryError, OSError, ValueError) as exc:
        print(f"Migration failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
