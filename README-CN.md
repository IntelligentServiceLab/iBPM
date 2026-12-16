# iBPM：大模型辅助的业务流程智能建模系统

[English](README.md) · [在线体验 iBPM](http://43.136.44.241/)

## 项目简介

iBPM 把自然语言需求接入可编辑的业务流程建模工作台。用户可以**推荐式建模**，从流程库找到相近的历史流程并复用，也可以**生成式建模**，根据当前需求生成新流程。两条路径的结果都可在 BPMN 编辑器中调整、保存和导出。

## 系统架构

| 层次 | 组成与职责 |
|---|---|
| 前端交互层 | React 工作台、bpmn-js 编辑器和 Graphviz WASM 预览。提交需求、渲染流程、编辑节点与连线，以及管理流程库和批量导入任务。 |
| 业务处理层 | FastAPI 处理登录、权限隔离、流程版本、文件导入和建模请求。导入任务写入 SQLite，由独立 Worker 领取、完成并更新进度。 |
| 智能处理层 | 在线查询改写、BM25 与 Embedding 混合检索，以及 Qwen 和微调 Llama 生成。程序完成结构化解析、确定性展开、结构校验、BPMN 转换与布局。Worker 在入库时生成流程描述、计算向量并发布索引。 |
| 数据管理层 | SQLite 保存账号、流程版本、任务、描述、向量和用户快照。可选的公共流程基线以独立目录提供源文件、描述、向量缓存与校验清单。 |

前端通过 API 请求业务处理层。推荐读取已发布索引，建模结果返回编辑器。批量上传进入队列，Worker 把处理结果发布到上传者的库。

## 主要功能

- **推荐式建模。** 对需求进行查询改写，在授权流程描述上计算 BM25 词项分数和 Embedding 向量点积分数。两路分数分别做 min–max 归一化，再以 20% 和 80% 融合，工作台取排名最高的候选。发布配置关闭额外重排序。
- **生成式建模。** `qwen_plan` 和 `llama_plan` 输出 GenerationPlan 1.0 JSON，由程序解析、校验并确定性展开为 ProcessGraph 1.1。`qwen` 直接输出 ProcessGraph 1.1。程序再校验图结构，映射为 BPMN 元素，并生成图形坐标和连线。用户主动发起生成。
- **编辑与流程管理。** 打开 DOT/GV 或 BPMN 文件，预览和编辑支持的流程，导出 BPMN、SVG 或 PNG。公共流程供浏览复用，个人库按账号隔离。
- **批量入库。** 上传 ZIP 后，后台逐项转换，生成流程描述、计算向量并发布个人索引。界面展示处理状态和可重试的失败项。

## 系统展示

工作台将需求输入与流程画布放在同一界面。切换 Recommendation 或 Generation 后可用对应方式建模。Import 与 Export 用于文件交换。Process Library 提供 Public examples、My processes，以及启用完整模式后的 Import tasks 和任务进度。

## 项目结构

```text
app/
  schemas.py                        ProcessGraph
  services/
    assistant.py                    推荐与生成路由
    generation.py                   图结构校验与 BPMN 转换
    plan_json.py                    结构化 JSON 解析
    process_representation.py       ProcessGraph 校验
    dot_to_bpmn.py                  DOT/GV 转 BPMN 与布局
    bpmn_to_dot.py                  BPMN 转 DOT
    process_graph_to_bpmn*.py       ProcessGraph 转 BPMN XML 与布局
    import_worker.py                ZIP 文件逐项转换
    library_pipeline.py             描述、向量和索引快照
evaluation/generation/              GenerationPlan 契约、数据模型和展开器
model2text/                         流程描述生成、查询改写和混合检索
frontend/                           React 工作台与 bpmn-js 编辑器
scripts/                            初始化、迁移、导入进程、推理与训练
deploy/                             依赖清单
examples/                           自编 DOT、BPMN 和 ZIP 样例
```

转换与生成实现索引见 [实现导航](docs/IMPLEMENTATION-CN.md)。

## 环境与资源准备

使用 Python 3.11、Node.js 24 和浏览器。完整入库需要支持 CUDA 的 NVIDIA GPU 与匹配的驱动、PyTorch、Transformers、PEFT、Accelerate 和 bitsandbytes。

| 功能 | 所需资源 |
|---|---|
| 账号、编辑、导入导出和个人保存 | 新建或迁移后的 SQLite。可用随包自编样例。 |
| 推荐与公共库 | 授权公共基线或个人已发布索引，匹配的 `text-embedding-3-large` 服务及 DeepSeek 查询改写。读取现有索引不要求本地描述模型。 |
| Qwen 生成 | 有权限的 OpenAI 兼容 Qwen API、模型名和密钥。 |
| 微调 Llama 生成 | Llama 3.1 8B Instruct、匹配的**生成 Adapter**、Prompt、模型登记清单和身份文件，或兼容的远程 Llama 服务。 |
| ZIP 完整入库 | Meta Llama 3 8B Instruct、匹配的**描述 Adapter**、Embedding API 与运行中的导入 Worker。 |

基础模型来源、路径、缓存格式和构建命令见 [模型与数据资源](docs/RESOURCES.md)。权重、Adapter、预建公共语料及索引由具有授权的提供方另行提供。

## 快速启动

### 1. 安装依赖并选择配置

准备 Python 3.11 和 Node.js 24，在 Linux 或 macOS 的项目根目录运行。

```bash
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -r deploy/linux/requirements-cpu.txt
cp -n .env.light.example .env.light
profile=.env.light
```

- **轻量模式。** 保持使用 `.env.light`，即可以 SQLite 体验账号、编辑和个人流程保存。这些功能无需模型或 API 密钥。
- **完整入库。** 在支持 CUDA 的 Linux 主机安装 [CUDA PyTorch](https://pytorch.org/get-started/locally/) 和 [GPU 依赖](docs/RESOURCES.md#cpu-与-gpu-依赖--dependencies)。在同一终端执行 `cp -n .env.full.example .env.full` 和 `profile=.env.full`。在配置文件中将 `LLAMA3_BASE_MODEL_PATH` 和 `LLAMA3_LORA_PATH` 指向本机描述模型和 Adapter，并填入 Embedding、DeepSeek 的接口地址与密钥。

Linux 如果缺少 `venv`，安装发行版对应的 Python 3.11 venv 软件包。macOS 使用轻量模式，开启推荐时安装 macOS 版 PyTorch。完整入库的 Worker 可运行在 Linux GPU 主机上。

### 2. 按需开启建模功能

编辑项目根目录中选定的配置文件。

| 要开启的功能 | 配置项 |
|---|---|
| Qwen 生成 | 将 `FLOWSEEK_GENERATION_ENABLED` 和 `QWEN_PLAN_EXPERIMENTAL_ENABLED` 设为 `true`，将 `GENERATION_PROVIDER` 设为 `qwen_plan`，并填入 `GENERATION_ENDPOINT`、`GENERATION_MODEL` 和 `GENERATION_API_KEY`。 |
| 使用已有索引推荐 | 轻量模式需要安装 CPU PyTorch。将 `FLOWSEEK_RECOMMENDATION_ENABLED` 设为 `true`，填入 `OPENAI_*` 和 `DEEPSEEK_*` 对应的接口地址与密钥，按[资源说明](docs/RESOURCES.md#服务开关--service-configuration)配置授权公共基线或已发布的个人索引。 |
| 微调 Llama 生成 | 按[模型和服务配置](docs/RESOURCES.md#下载哪些模型--model-downloads)准备本地推理环境或远程服务。 |

### 3. 初始化并启动

模板使用 `./runtime/library.sqlite3`。如果改了 `PROCESS_LIBRARY_DB_PATH`，请在下方命令中使用同一路径。已有数据库按[迁移说明](docs/RESOURCES.md#两种配置--two-profiles)操作。

```bash
python -m scripts.manage_accounts --database ./runtime/library.sqlite3 --initialize
python -m scripts.serve_configured --env-file "$profile" --service check &&
python -m scripts.serve_configured --env-file "$profile" --service backend
```

配置检查通过后，保持后端运行。在项目根目录另开一个终端启动前端。

```bash
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

打开 `http://127.0.0.1:5173`。若运行在远程服务器，可用 SSH 转发 5173 端口进行个人试用。多人通过公网访问时按[部署配置](docs/RESOURCES.md#服务开关--service-configuration)设置入口。

完整入库还需在项目根目录另开终端启动 Worker。

```bash
.venv/bin/python -m scripts.serve_configured --env-file .env.full --service worker
```
## 使用示例

1. **打开与编辑。** 注册登录，通过 Import 打开 `examples/equipment-request.bpmn`，修改节点并保存到 My processes。
2. **复用或生成。** 配好索引后，在 Recommendation 输入「提交设备申请并结束流程」。配好 Qwen 或 Llama 后切换 Generation，输入「员工提交报销，主管审查，批准后归档，否则退回」。
3. **批量上传。** 完整模式下在 Import tasks 上传 `examples/processes.zip`，观察进度。完成后用同一账号在 My processes 或推荐模式中查找流程。
