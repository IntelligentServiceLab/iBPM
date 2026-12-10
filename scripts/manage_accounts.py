"""Explicitly initialize or back up/upgrade the configured shared SQLite database."""
import argparse
import json
from pathlib import Path

from app.services.library_store import _connect, _initialize, migrate_library


def initialize(database):
    path = Path(database).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb'):
        pass
    with _connect(str(path), write=True) as c:
        _initialize(c)
    return {"status": "initialized", "schema_version": 4, "database": str(path)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--initialize', action='store_true')
    action.add_argument('--migrate', action='store_true')
    parser.add_argument('--backup')
    args = parser.parse_args()
    print(json.dumps(initialize(args.database) if args.initialize else migrate_library(args.database, args.backup)))


if __name__ == '__main__':
    main()
