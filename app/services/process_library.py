"""SQLite-backed persistence boundary for reviewed FlowSeek process models."""

from __future__ import annotations

from xml.etree import ElementTree

from pydantic import ValidationError

from app.schemas import ProcessGraph, ProcessModelUploadRequest, ProcessModelUploadResponse
from app.services.library_store import ProcessLibraryError, publish_version
from app.services.process_representation import validate_process_graph
from model2text.dot_utils import DotPreparationError, prepare_dot_preview

__all__ = [
    "BpmnValidationError", "ProcessArtifactValidationError", "ProcessLibraryError",
    "publish_process_model", "validate_bpmn_xml", "validate_process_artifact",
]


class BpmnValidationError(ValueError):
    """Raised when an uploaded BPMN document fails structural validation."""


class ProcessArtifactValidationError(ValueError):
    """Raised when a notation-neutral publication payload is inconsistent or unsafe."""


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def validate_bpmn_xml(content: str) -> None:
    """Validate the minimum BPMN structure accepted by the publication boundary."""

    try:
        root = ElementTree.fromstring(content)
    except ElementTree.ParseError as exc:
        raise BpmnValidationError("BPMN XML 格式无效") from exc

    if _local_name(root.tag) != "definitions":
        raise BpmnValidationError("XML 根节点必须是 BPMN definitions")

    processes = [element for element in root.iter() if _local_name(element.tag) == "process"]
    if not processes:
        raise BpmnValidationError("BPMN XML 必须包含至少一个 process")

    for process in processes:
        elements_by_id = {
            element_id: element
            for element in process.iter()
            if (element_id := element.attrib.get("id"))
        }
        element_types = {_local_name(element.tag) for element in process.iter()}
        if "startEvent" not in element_types or "endEvent" not in element_types:
            raise BpmnValidationError("BPMN process 必须包含开始事件和结束事件")

        sequence_flows = [
            element for element in process.iter() if _local_name(element.tag) == "sequenceFlow"
        ]
        if not sequence_flows:
            raise BpmnValidationError("BPMN process 必须包含至少一条 sequenceFlow")

        for flow in sequence_flows:
            source_ref = flow.attrib.get("sourceRef")
            target_ref = flow.attrib.get("targetRef")
            if not source_ref or not target_ref:
                raise BpmnValidationError("每条 sequenceFlow 必须包含 sourceRef 和 targetRef")
            if source_ref not in elements_by_id or target_ref not in elements_by_id:
                raise BpmnValidationError("sequenceFlow 引用了不存在的流程节点")


def validate_process_artifact(request: ProcessModelUploadRequest) -> ProcessGraph | None:
    """Validate the submitted representation and return its normalized graph when present."""

    if len(request.content.encode("utf-8")) > 2_000_000:
        raise ProcessArtifactValidationError("Process content exceeds 2 MB")
    if request.format in {"bpmn_xml", "pnml"} and any(
        declaration in request.content.upper() for declaration in ("<!DOCTYPE", "<!ENTITY")
    ):
        raise ProcessArtifactValidationError("DTD/entity declarations are not accepted")

    if request.format == "bpmn_xml":
        if request.notation != "bpmn":
            raise ProcessArtifactValidationError("BPMN XML 必须声明 notation=bpmn")
        validate_bpmn_xml(request.content)
        return request.normalized_graph

    if request.format == "dot":
        if request.notation not in {"workflow_graph", "unknown"}:
            raise ProcessArtifactValidationError("DOT 源文件的记法声明与当前导入规则不一致")
        try:
            prepare_dot_preview(request.content, max_bytes=2_000_000)
        except DotPreparationError as exc:
            raise ProcessArtifactValidationError(str(exc)) from exc
        return request.normalized_graph

    if request.format == "process_graph_json":
        try:
            graph = request.normalized_graph or ProcessGraph.model_validate_json(request.content)
        except (ValidationError, ValueError) as exc:
            raise ProcessArtifactValidationError("ProcessGraph JSON 格式无效") from exc
        if graph.notation != request.notation:
            raise ProcessArtifactValidationError("ProcessGraph notation 与提交声明不一致")
        common, notation = validate_process_graph(graph)
        issues = [*common.issues, *notation.issues]
        if issues:
            raise ProcessArtifactValidationError("；".join(issue.message for issue in issues))
        return graph

    if request.format == "pnml":
        if request.notation != "petri_net":
            raise ProcessArtifactValidationError("PNML 必须声明 notation=petri_net")
        try:
            root = ElementTree.fromstring(request.content)
        except ElementTree.ParseError as exc:
            raise ProcessArtifactValidationError("PNML XML 格式无效") from exc
        if _local_name(root.tag).lower() != "pnml":
            raise ProcessArtifactValidationError("PNML 根节点必须是 pnml")
        return request.normalized_graph

    raise ProcessArtifactValidationError("暂不支持该流程表示格式")


def publish_process_model(
    request: ProcessModelUploadRequest,
    database_path: str,
    idempotency_key: str | None = None,
) -> ProcessModelUploadResponse:
    """Validate and atomically publish a version, independent of model availability."""
    normalized = validate_process_artifact(request)
    if normalized is not None:
        request = request.model_copy(update={"normalized_graph": normalized})
    return publish_version(request, database_path, idempotency_key)
