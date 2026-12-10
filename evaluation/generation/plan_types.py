"""Isolated GenerationPlan draft field contract; no expansion or production wiring."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

Text = Annotated[str, Field(min_length=1, max_length=1000)]
LaneKey = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]


class DraftObject(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Endpoint(DraftObject):
    name: Text
    lane: LaneKey | None


class Lane(DraftObject):
    key: LaneKey
    name: Text


class Activity(Endpoint):
    type: Literal["activity"]


class Unresolved(Endpoint):
    type: Literal["unresolved"]
    name: Annotated[str, Field(min_length=1, max_length=995)]
    known_content: Text
    question: Text


class ConditionBranch(DraftObject):
    kind: Literal["condition"]
    condition: Text
    steps: list[Step]


class DefaultBranch(DraftObject):
    kind: Literal["default"]
    steps: list[Step]


Branch = Annotated[ConditionBranch | DefaultBranch, Field(discriminator="kind")]


class ParallelBranch(DraftObject):
    steps: Annotated[list[Step], Field(min_length=1)]


class Exclusive(DraftObject):
    type: Literal["xor"]
    split_lane: LaneKey | None
    merge_lane: LaneKey | None
    branches: Annotated[list[Branch], Field(min_length=2, max_length=20)]


class Inclusive(DraftObject):
    type: Literal["or"]
    split_lane: LaneKey | None
    merge_lane: LaneKey | None
    branches: Annotated[list[Branch], Field(min_length=2, max_length=20)]


class Parallel(DraftObject):
    type: Literal["and"]
    split_lane: LaneKey | None
    merge_lane: LaneKey | None
    branches: Annotated[list[ParallelBranch], Field(min_length=2, max_length=20)]


class Loop(DraftObject):
    type: Literal["loop"]
    entry_lane: LaneKey | None
    decision_lane: LaneKey | None
    body: Annotated[list[Step], Field(min_length=1)]
    continue_condition: Text
    exit_condition: Text


class Flow(DraftObject):
    start: Endpoint
    end: Endpoint
    steps: Annotated[list[Step], Field(min_length=1)]


class Subprocess(Endpoint):
    type: Literal["subprocess"]
    flow: Flow


Step = Annotated[Activity | Unresolved | Exclusive | Inclusive | Parallel | Loop | Subprocess,
                 Field(discriminator="type")]

for _model in (ConditionBranch, DefaultBranch, ParallelBranch, Exclusive, Inclusive,
               Parallel, Loop, Flow, Subprocess):
    _model.model_rebuild()


class Plan(DraftObject):
    version: Literal["1.0"]
    status: Literal["plan"]
    title: Annotated[str, Field(min_length=1, max_length=200)]
    lanes: Annotated[list[Lane], Field(max_length=100)]
    flow: Flow


class Unsupported(DraftObject):
    version: Literal["1.0"]
    status: Literal["unsupported"]
    reason: Text
    limitations: Annotated[list[Text], Field(min_length=1)]


DRAFT_ADAPTER = TypeAdapter(Annotated[Plan | Unsupported, Field(discriminator="status")])


def generation_plan_schema() -> dict:
    """Generate schema from the same draft types used by isolated field checks."""
    return DRAFT_ADAPTER.json_schema()
