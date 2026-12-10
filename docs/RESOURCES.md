# 模型、数据与运行配置 / Models, data and runtime setup

## 两种配置 / Two profiles

| 配置 / Profile | 所需组件 / Requirements |
|---|---|
| `.env.light` | 从 `.env.light.example` 复制。SQLite 和 CPU 直依赖即可启动账号、编辑器和个人库。开启已有索引检索时安装 CPU PyTorch、加入授权索引和查询服务。Qwen 可独立启用。 / Copy the light template. SQLite and CPU dependencies support accounts, editing and private saves. Cached retrieval also needs CPU PyTorch, an authorized index and query services. Qwen can be enabled independently. |
| `.env.full` | 从 `.env.full.example` 复制。API 与 Worker 共用同一 SQLite、Embedding 端点和配置。Worker 加载本地描述模型，需要 CUDA 环境。可选公共基线与生成服务。 / Copy the full template. The API and worker share SQLite and embedding configuration. The local description worker requires CUDA. Public data and generation are configurable. |

`PROCESS_LIBRARY_DB_PATH` 默认为 `./runtime/library.sqlite3`。首次执行 `python -m scripts.manage_accounts --database ./runtime/library.sqlite3 --initialize`。对于已存在的库，使用 `python -m scripts.manage_accounts --database ./runtime/library.sqlite3 --migrate --backup ./runtime/library.pre-migration.sqlite3`。备份路径应指向一个新文件。 / Run from the repository root. Use the same database path in the profile and choose an unused backup filename.

## 下载哪些模型 / Model downloads

| 用途 / Role | 基础模型与变量 / Base model and variables | 另行准备 / Prepare separately |
|---|---|---|
| 流程描述 / Process descriptions (`model2text/`) | [Meta Llama 3 8B Instruct on ModelScope](https://www.modelscope.cn/models/LLM-Research/Meta-Llama-3-8B-Instruct) → `LLAMA3_BASE_MODEL_PATH` | 同基座训练的描述 LoRA → `LLAMA3_LORA_PATH`。Obtain the matching description adapter from its owner or train with authorized data. |
| 微调流程生成 / Fine-tuned generation | [Meta Llama 3.1 8B Instruct on ModelScope](https://www.modelscope.cn/models/LLM-Research/Meta-Llama-3.1-8B-Instruct) → `LLAMA_BASE_MODEL_PATH` | 匹配的生成 LoRA → `LLAMA_ADAPTER_PATH`。还需原 Prompt、模型清单与模型身份。The base model alone does not provide the trained GenerationPlan adapter. |
| API 生成 / API generation | `GENERATION_ENDPOINT`、`GENERATION_MODEL`（模板 `qwen-plus`）、`GENERATION_API_KEY` | 向服务商获得有效模型授权。Use an authorized OpenAI-compatible Qwen endpoint. |
| Embedding 与查询改写 / Query services | `OPENAI_BASE_URL`、`OPENAI_API_KEY`、`DEEPSEEK_BASE_URL`、`DEEPSEEK_API_KEY` | 向量协议为 `text-embedding-3-large`、3072 维。Index and query embeddings need the same compatible vector space and configured endpoint. |

下载基础模型时按模型卡许可获取完整模型目录，包括配置、Tokenizer、权重索引和权重分片。生成端需要 `LLAMA_MODEL_MANIFEST`（文件名到 SHA-256 的记录）、`LLAMA_PLAN_PROMPT_FILE`、`LLAMA_PLAN_IDENTITY_FILE`。模型身份含 `model`、`adapter_sha256`、`prompt_sha256`、`model_files_sha256`。服务以 [加载器](../scripts/serve_llama_plan.py) 的哈希规则校验。The model manifest has the shape `{"files":{"config.json":{"sha256":"..."}}}`. Obtain the identity file and original prompt for the chosen generation checkpoint from its holder. The description and generation adapters are separate resources. The release contains neither adapter and provides no adapter download URL.

## CPU 与 GPU 依赖 / Dependencies

使用 Python 3.11，在项目根目录激活快速启动中创建的虚拟环境。 / Activate the Python 3.11 environment from Quick start at the project root.

在轻量模式下使用已有索引时，在 Linux 安装 CPU PyTorch。macOS 执行 `python -m pip install torch==2.14.1`。 / For cached retrieval in the lightweight profile, install CPU PyTorch with the command below on Linux. On macOS, install the same version from PyPI.

```bash
python -m pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cpu
```

完整 Worker 以及本地 Llama 生成服务使用 GPU 环境。先按 [PyTorch 安装选择器](https://pytorch.org/get-started/locally/) 安装与显卡和驱动匹配的 **CUDA** wheel，再装 GPU 依赖。

```bash
python -m pip install -r deploy/windows/requirements-local.txt
python -m pip check
python -c "import torch, transformers, peft, accelerate, bitsandbytes; assert torch.cuda.is_available() and torch.cuda.is_bf16_supported(); print(torch.__version__)"
```

`requirements-local.txt` 复用 CPU 直依赖并补充 Transformers、PEFT、Accelerate、bitsandbytes。通过启动环境限制 Llama 生成服务只看到一块 GPU，例如在启动该进程的终端执行 `export CUDA_VISIBLE_DEVICES=0`。GPU 组合和真实权重仍需在目标主机实测。The inference loader uses NF4 and bfloat16.

## 服务开关 / Service configuration

- **推荐 / Recommendation** — `FLOWSEEK_RECOMMENDATION_ENABLED=true` and `FLOWSEEK_RECOMMENDATION_PROVIDER=model2text`. 使用已发布的个人索引时，同时设置 `FLOWSEEK_LIBRARY_ONLY=true` 和 `PROCESS_LIBRARY_INDEX_ENABLED=true`。公共基线模式设置 `FLOWSEEK_LIBRARY_ONLY=false`。发布配置使用 presence 策略并关闭重排序。
- **Qwen** — `FLOWSEEK_GENERATION_ENABLED=true`、`GENERATION_PROVIDER=qwen_plan`、`QWEN_PLAN_EXPERIMENTAL_ENABLED=true`。The alternative direct-graph provider name is `qwen`.
- **Llama** — `FLOWSEEK_GENERATION_ENABLED=true`、`GENERATION_PROVIDER=llama_plan`、`LLAMA_PLAN_EXPERIMENTAL_ENABLED=true`。填写身份文件和 `LLAMA_PLAN_ENDPOINT`（本机服务默认 `http://127.0.0.1:8011`），若启用鉴权则让调用方和服务共用 `LLAMA_PLAN_API_KEY`。Start the local service with `python -m scripts.serve_configured --env-file .env.full --service llama`. Remote service clients use the compatible endpoint and identity settings.
- **ZIP 完整入库 / ZIP ingestion** — `PROCESS_LIBRARY_UPLOAD_ENABLED=true`、`PROCESS_LIBRARY_IMPORT_ENABLED=true`、`PROCESS_LIBRARY_INDEX_ENABLED=true`。Run the separate worker with the same profile as the API. Database and resource errors are surfaced in configuration checks or task status.
- **公网部署 / Public deployment** — Use HTTPS, `APP_ENV=production`, `AUTH_COOKIE_SECURE=true` and an explicit HTTPS `AUTH_ALLOWED_ORIGINS`. Proxy `/api/` to the API after stripping that prefix. Provider and database credentials belong in a local environment file or environment variables.

## 公共基线及重建 / Public baseline and rebuild

授权基线应包含 `dataset/`、`cache/dataset/descriptions.json`、`cache/dataset/embeddings.pt`、`manifest.json`。默认存放在 `runtime/public/`，同时开启 `PROCESS_LIBRARY_BASELINE_BROWSE_ENABLED`，将经信任的清单哈希写入 `PUBLIC_BASELINE_MANIFEST_SHA256`。向量记录使用 `main_hybrid_retrieval_v1`。校验包括源文件、描述与向量索引行的对应关系。Use only trusted caches from authorized sources. Existing project data has no public download in this release.

用自有 GV 重新构建时，先按完整模式配置描述模型和 Embedding 服务，然后运行：

```bash
FLOWSEEK_ENV_FILE=.env.full python -m scripts.build_index --dataset-dir runtime/source-gv --cache-dir runtime/build-cache
python -m scripts.package_baseline --dataset runtime/source-gv --cache runtime/build-cache/source-gv --output runtime/public
```

将最后输出的哈希填入配置，改用公共基线模式。Changing the embedding provider or vector space requires rebuilding the compatible index. Existing private snapshots are scoped to their owners and versioned in SQLite.

## 维护和许可 / Maintenance and licenses

- 离线测试使用 `python -m pytest -q` 及前端 `npm test`。可另行安装 `pytest==9.1.1`。公开发布前请确认自有素材和贡献授权。
- [train_mad_sft.py](../scripts/train_mad_sft.py) 与 [run_stage7_llama.py](../scripts/run_stage7_llama.py) 保留训练入口。原训练方案要求匹配的数据版本、样本量和文件哈希。训练数据与环境由用户自行准备。
- 项目级许可证由权利人决定。Third-party packages retain their upstream terms. In particular, follow bpmn-js watermark requirements, the terms of Viz.js/Graphviz when distributing browser assets, and the Meta model licenses. The sample processes are synthetic.
