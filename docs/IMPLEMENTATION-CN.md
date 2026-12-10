# 实现导航

[English](IMPLEMENTATION.md)

## 文件转换与布局

| 路径 | 实现 |
|---|---|
| DOT/GV → BPMN | [DotToBpmnConverter.convert](../app/services/dot_to_bpmn.py) 解析 DOT、识别节点和分支、归一化控制流，并生成带图形坐标的可编辑 BPMN XML。对于不支持的输入，API 可以返回源文件预览。 |
| BPMN → DOT | [convert_bpmn_to_dot](../app/services/bpmn_to_dot.py) 提取支持的控制流和分支条件。ZIP 导入进程使用转换结果做流程语义处理，并保留源文件。命令行入口为 `python -m scripts.convert_bpmn_to_dot INPUT.bpmn OUTPUT.gv`。 |
| ProcessGraph → BPMN | [版本分派入口](../app/services/process_graph_to_bpmn.py) 调用 [ProcessGraph 1.1 转换器](../app/services/process_graph_to_bpmn_v11.py)。转换器检查作用域和成对的控制流块，计算节点位置并写入 BPMN 图形交换信息，包括图形边界和连线路径点。 |
| 标签布局 | [bpmn_layout_text.py](../app/services/bpmn_layout_text.py) 为转换器计算标签换行和尺寸。 |

## 生成与校验

1. [qwen_plan](../evaluation/generation/plan_provider.py) 和 [llama_plan](../app/services/llama_plan.py) 接收 GenerationPlan 1.0 JSON。Llama 生成接口支持本地或远程推理服务。程序依次[解析 JSON](../app/services/plan_json.py)、[校验计划](../evaluation/generation/plan_types.py)，再[确定性展开](../evaluation/generation/plan_expander.py)为 ProcessGraph 1.1。字段定义见 [GenerationPlan 契约](../evaluation/generation/generation-plan-1.0-frozen.json)。
2. 直接生成图结构的 [qwen](../app/services/qwen_generation.py) 接口解析 ProcessGraph 1.1 JSON。共用的[生成路由](../app/services/generation.py)检查图形记法、执行[流程图结构校验](../app/services/process_representation.py)、调用 BPMN 转换，并校验生成的 [BPMN XML](../app/services/process_library.py)。
3. 模型输出计划或图结构。程序负责展开计划、检查引用和控制流、生成 XML 和计算布局。通过校验的结果由工作台加载。

## 检索与入库

- [检索器](../model2text/retriever.py) 实现 BM25、向量评分和分数融合。[授权检索](../app/services/authorized_retrieval.py) 从公共基线和当前用户已发布的个人快照组织检索范围。
- [导入 API](../app/import_api.py) 处理 ZIP 上传、任务状态和重试。[导入进程](../app/services/import_worker.py) 转换文件，[入库流程](../app/services/library_pipeline.py) 生成描述和向量、构建索引并发布个人快照。
- 使用 [build_index.py](../scripts/build_index.py) 构建公共索引，使用 [package_baseline.py](../scripts/package_baseline.py) 封装可信缓存。配置见[模型与数据资源](RESOURCES.md)。
