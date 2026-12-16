# iBPM：大模型辅助的业务流程智能建模系统

[简体中文](README-CN.md) · [Try iBPM online](http://43.136.44.241/)

## Introduction

iBPM is a large-model-assisted business process modeling workbench. Given a natural-language requirement, users can **reuse a historical process** found by recommendation or **generate a new process** for the requirement. Both workflows lead to an editable BPMN diagram that users can save and export.

## Architecture

| Layer | Components and responsibilities |
|---|---|
| Frontend interaction | A React workbench uses bpmn-js for editing and Graphviz WASM for previews. Users submit requirements, edit diagrams and manage libraries and imports. |
| Business processing | FastAPI handles accounts, access control, versioned processes, uploads and modeling requests. An independent worker claims queued SQLite import tasks and records progress. |
| Intelligent processing | Query rewriting, hybrid BM25 and embedding retrieval, and generation through Qwen or fine-tuned Llama. Application code parses outputs, expands plans, validates graphs, converts them to BPMN and lays out diagrams. The ingestion worker generates descriptions, computes vectors and publishes indexes. |
| Data management | SQLite stores accounts, versions, task state, descriptions, vectors and private snapshots. An optional external public baseline contains source files, descriptions, cached vectors and an integrity manifest. |

The frontend calls the business API. Recommendation reads published indexes and returns an editable process. ZIP uploads enter the task queue and the worker publishes results to the uploader's library.

## Features

- **Recommendation.** iBPM rewrites the requirement and scores authorized descriptions using BM25 and embedding dot products. It min–max normalizes each score set, weights them at 20% and 80%, and opens the highest-ranked candidate. The release profiles disable extra reranking.
- **Generation.** `qwen_plan` and `llama_plan` return GenerationPlan 1.0 JSON. Program code parses, validates and deterministically expands it into ProcessGraph 1.1. `qwen` returns ProcessGraph 1.1 directly. The backend validates the graph, maps it to BPMN and computes diagram coordinates and edge routing. Users invoke generation explicitly.
- **Editing and libraries.** Open DOT/GV or BPMN files, preview and edit supported processes, and export BPMN, SVG or PNG. Browse public examples and manage private processes within your account.
- **Batch ingestion.** Upload a ZIP and track item conversion, description generation, vector indexing and private snapshot publication. Retry eligible failed items from the task list.

## Interface

The workbench puts the requirements composer beside the process canvas. Select Recommendation or Generation in the assistant. Import and Export exchange files with the editor. Process Library contains Public examples, My processes and, in the full profile, Import tasks with task progress.

## Project structure

```text
app/
  schemas.py                        ProcessGraph
  services/
    assistant.py                    Recommendation / generation routing
    generation.py                   Graph validation → BPMN
    plan_json.py                    Structured JSON parsing
    process_representation.py       ProcessGraph validation
    dot_to_bpmn.py                  DOT/GV → BPMN and layout
    bpmn_to_dot.py                  BPMN → DOT
    process_graph_to_bpmn*.py       ProcessGraph → BPMN XML and diagram layout
    import_worker.py                ZIP item conversion
    library_pipeline.py             Descriptions, embeddings and snapshots
evaluation/generation/              GenerationPlan schema, parser models and expander
model2text/                         Description generation, query rewrite and hybrid retrieval
frontend/                           React workbench and bpmn-js editor
scripts/                            Setup, migration, worker, providers and training
deploy/                             Dependency specifications
examples/                           Synthetic DOT, BPMN and ZIP samples
```

See the [implementation map](docs/IMPLEMENTATION.md) for conversion and validation entry points.

## Environment and resources

Use Python 3.11, Node.js 24 and a browser. Full ingestion requires a CUDA-capable NVIDIA GPU, compatible drivers, CUDA PyTorch, Transformers, PEFT, Accelerate and bitsandbytes.

| Feature | Required resources |
|---|---|
| Accounts, editor, import/export and private saves | Initialized or migrated SQLite. Synthetic examples are included. |
| Recommendation and public library | An authorized public baseline or published private snapshot, a compatible `text-embedding-3-large` service and DeepSeek query rewriting. Existing indexes can be searched without a local description model. |
| Qwen generation | An authorized OpenAI-compatible Qwen endpoint, model and API key. |
| Fine-tuned Llama generation | Llama 3.1 8B Instruct, its **generation adapter**, matching prompt, model manifest and identity file, or a compatible remote Llama service. |
| Full ZIP ingestion | Meta Llama 3 8B Instruct, its **description adapter**, an embedding service and a running import worker. |

See [model and data resources](docs/RESOURCES.md) for model sources, paths, cache format and index commands. Weights, adapters, prebuilt public data and indexes are separate resources that need authorization.

## Quick start

### 1. Install and select a profile

Use Python 3.11 and Node.js 24. Run from the project root on Linux or macOS.

```bash
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r deploy/linux/requirements-cpu.txt
cp -n .env.light.example .env.light
profile=.env.light
```

- **Lightweight.** Keep `.env.light` to try accounts, editing and private saves with SQLite. No model or API key is needed for these features.
- **Full ingestion.** On a CUDA-enabled Linux machine, install [CUDA PyTorch](https://pytorch.org/get-started/locally/) and the [GPU dependencies](docs/RESOURCES.md#cpu-与-gpu-依赖--dependencies). Run `cp -n .env.full.example .env.full` and `profile=.env.full` in the same terminal. Set your description base model and adapter paths in `LLAMA3_BASE_MODEL_PATH` and `LLAMA3_LORA_PATH`. Fill in the Embedding and DeepSeek endpoints and keys in the profile.

On Linux, install your distribution's Python 3.11 venv package if `venv` is missing. On macOS, use the lightweight profile and the macOS PyTorch wheel if you enable recommendation. A Linux GPU host can run the full worker.

### 2. Configure optional modeling features

Edit the selected profile file in the project root.

| To enable | Set in the profile |
|---|---|
| Qwen generation | Set `FLOWSEEK_GENERATION_ENABLED=true`, `GENERATION_PROVIDER=qwen_plan` and `QWEN_PLAN_EXPERIMENTAL_ENABLED=true`. Fill in `GENERATION_ENDPOINT`, `GENERATION_MODEL` and `GENERATION_API_KEY`. |
| Recommendation with existing indexes | Install CPU PyTorch when using the lightweight profile. Set `FLOWSEEK_RECOMMENDATION_ENABLED=true` and fill in the `OPENAI_*` and `DEEPSEEK_*` endpoint/key pairs. Configure an authorized public baseline or a published private index as described in the [resource guide](docs/RESOURCES.md#服务开关--service-configuration). |
| Fine-tuned Llama generation | Follow the [model and service configuration](docs/RESOURCES.md#下载哪些模型--model-downloads) for local or remote inference. |

### 3. Initialize and start

The templates use `./runtime/library.sqlite3`. If you change `PROCESS_LIBRARY_DB_PATH`, use that same path below. Follow the [migration instructions](docs/RESOURCES.md#两种配置--two-profiles) for an existing database.

```bash
python -m scripts.manage_accounts --database ./runtime/library.sqlite3 --initialize
python -m scripts.serve_configured --env-file "$profile" --service check &&
python -m scripts.serve_configured --env-file "$profile" --service backend
```

After the check passes, leave the backend running. Open a second terminal at the project root and start the frontend.

```bash
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Open `http://127.0.0.1:5173`. When running on a remote server, forward port 5173 through SSH for a private trial. For public access, use the [deployment settings](docs/RESOURCES.md#服务开关--service-configuration).

Full ingestion also needs the worker. In a separate terminal at the project root, run:

```bash
.venv/bin/python -m scripts.serve_configured --env-file .env.full --service worker
```
## Usage examples

1. **Open and edit.** Register and sign in. Use Import to open `examples/equipment-request.bpmn`, edit a node and save the result to My processes.
2. **Reuse or generate.** With an index configured, use Recommendation with “Submit an equipment request and finish the process.” With a generator configured, try “An employee submits an expense, the supervisor reviews it, then archives it if approved or returns it otherwise.”
3. **Batch upload.** In the full profile, upload `examples/processes.zip` under Import tasks. Follow progress and find ready items in My processes or through the same account's recommendation session.
