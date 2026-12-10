"""Usage: python -m scripts.convert_bpmn_to_dot input.bpmn output.gv"""

import argparse
import sys
from pathlib import Path

from app.services.bpmn_to_dot import convert_bpmn_to_dot


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = convert_bpmn_to_dot(args.input.read_text(encoding="utf-8-sig"))
    for message in result.warnings + result.errors:
        print(message, file=sys.stderr)
    if result.dot is None:
        print(result.status, file=sys.stderr)
        return 1
    args.output.write_text(result.dot, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
