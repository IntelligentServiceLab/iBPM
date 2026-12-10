"""Field-contract tests only, not expansion, semantics or Modeler acceptance."""
import copy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from evaluation.generation.plan_types import DRAFT_ADAPTER, generation_plan_schema

CASES = json.loads(Path("evaluation/generation/plan-draft/positive.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_positive_field_contract(case):
    assert DRAFT_ADAPTER.validate_python(case["plan"]).model_dump() == case["plan"]


@pytest.mark.parametrize("change", ["unknown", "lane_missing", "default_condition", "one_branch"])
def test_field_rejection(change):
    obj = copy.deepcopy(next(c["plan"] for c in CASES if c["id"] == "abstract-condition-skip"))
    branch = obj["flow"]["steps"][0]
    if change == "unknown":
        obj["edges"] = []
    elif change == "lane_missing":
        del obj["flow"]["start"]["lane"]
    elif change == "default_condition":
        branch["branches"][1]["condition"] = "无需处理"
    else:
        branch["branches"].pop()
    with pytest.raises(ValidationError):
        DRAFT_ADAPTER.validate_python(obj)


def test_unsupported_and_schema():
    result = {"version":"1.0", "status":"unsupported", "reason":"任意回跳", "limitations":["跨块回跳"]}
    assert DRAFT_ADAPTER.validate_python(result).model_dump() == result
    schema = generation_plan_schema()
    assert schema["discriminator"]["propertyName"] == "status"
    assert schema["$defs"]["DefaultBranch"]["additionalProperties"] is False
