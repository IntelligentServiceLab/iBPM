# Implementation map

[简体中文](IMPLEMENTATION-CN.md)

## File conversion and layout

| Path | Implementation |
|---|---|
| DOT/GV → BPMN | [DotToBpmnConverter.convert](../app/services/dot_to_bpmn.py) parses DOT, identifies nodes and branches, normalizes control flow and produces editable BPMN XML with diagram coordinates. The API can return a source preview for unsupported inputs. |
| BPMN → DOT | [convert_bpmn_to_dot](../app/services/bpmn_to_dot.py) extracts supported control flow and conditions. The ZIP worker uses this conversion for semantic processing and retains the source file. The CLI is `python -m scripts.convert_bpmn_to_dot INPUT.bpmn OUTPUT.gv`. |
| ProcessGraph → BPMN | The [version dispatcher](../app/services/process_graph_to_bpmn.py) routes to the [ProcessGraph 1.1 converter](../app/services/process_graph_to_bpmn_v11.py). The converter checks scopes and paired control-flow blocks, positions nodes, and writes BPMN Diagram Interchange shapes and edge waypoints. |
| Label layout | [bpmn_layout_text.py](../app/services/bpmn_layout_text.py) calculates label wrapping and dimensions for the converters. |

## Generation and validation

1. [qwen_plan](../evaluation/generation/plan_provider.py) and [llama_plan](../app/services/llama_plan.py) receive GenerationPlan 1.0 JSON. The Llama provider can call a local or remote inference service. The application [parses the JSON](../app/services/plan_json.py), [validates the plan](../evaluation/generation/plan_types.py) and [expands it deterministically](../evaluation/generation/plan_expander.py) to ProcessGraph 1.1. See the [GenerationPlan schema](../evaluation/generation/generation-plan-1.0-frozen.json).
2. The direct [qwen](../app/services/qwen_generation.py) provider parses ProcessGraph 1.1 JSON. The shared [generation router](../app/services/generation.py) checks the requested notation, runs [graph validation](../app/services/process_representation.py), dispatches BPMN conversion and checks the resulting [BPMN XML](../app/services/process_library.py).
3. The model supplies a plan or graph. Application code expands plans, checks references and control flow, generates the XML and computes the layout. The workbench loads the result after validation.

## Retrieval and ingestion

- The [retriever](../model2text/retriever.py) implements BM25, embedding scoring and score fusion. [Authorized retrieval](../app/services/authorized_retrieval.py) builds the searchable corpus from the public baseline and the user's published private snapshot.
- The [import API](../app/import_api.py) handles ZIP uploads, task status and retries. The [worker](../app/services/import_worker.py) converts files. The [ingestion pipeline](../app/services/library_pipeline.py) generates descriptions and embeddings, builds the index and publishes a private snapshot.
- Use [build_index.py](../scripts/build_index.py) to build the public baseline index and [package_baseline.py](../scripts/package_baseline.py) to package the trusted cache. See [models and data resources](RESOURCES.md) for configuration.
