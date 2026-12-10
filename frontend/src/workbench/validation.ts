import type { DraftMetadata, ProcessGraph, ProcessModelDetail, UploadRequest } from './types'

export function validateBpmnXml(xml: string): string | null {
  if (!xml.trim()) return 'Process content is required.'
  if (!xml.includes('<bpmn:definitions') && !xml.includes('<definitions')) {
    return 'The content is not valid BPMN XML.'
  }
  const document = new DOMParser().parseFromString(xml, 'application/xml')
  if (document.querySelector('parsererror')) {
    return 'The content is not valid BPMN XML.'
  }
  if (document.getElementsByTagNameNS('*', 'process').length === 0) {
    return 'The BPMN XML has no valid process definition.'
  }
  if (
    document.getElementsByTagNameNS('*', 'startEvent').length === 0 ||
    document.getElementsByTagNameNS('*', 'endEvent').length === 0
  ) {
    return 'The process must include start and end events.'
  }

  const elementsWithIds = new Set(
    Array.from(document.querySelectorAll('[id]')).map((element) => element.getAttribute('id')),
  )
  const sequenceFlows = Array.from(document.getElementsByTagNameNS('*', 'sequenceFlow'))
  if (sequenceFlows.length === 0) return 'The process must include at least one sequence flow.'
  for (const flow of sequenceFlows) {
    const sourceRef = flow.getAttribute('sourceRef')
    const targetRef = flow.getAttribute('targetRef')
    if (!sourceRef || !targetRef || !elementsWithIds.has(sourceRef) || !elementsWithIds.has(targetRef)) {
      return 'A sequence flow refers to a missing node.'
    }
  }

  const unnamedTasks = Array.from(document.getElementsByTagNameNS('*', 'task')).some(
    (task) => !task.getAttribute('name')?.trim(),
  )
  if (unnamedTasks) return 'Every task must have a name.'
  return null
}

export function buildUploadRequest(xml: string, metadata: DraftMetadata): UploadRequest | string {
  const xmlError = validateBpmnXml(xml)
  if (xmlError) return xmlError
  if (!metadata.title.trim()) return 'Enter a process name.'
  if (!metadata.description.trim()) return 'Enter a description.'
  return {
    format: 'bpmn_xml',
    content: xml,
    notation: 'bpmn',
    title: metadata.title.trim(),
    description: metadata.description.trim(),
    source_process_id: metadata.sourceProcessId,
    edit_summary: metadata.editSummary,
    source_version_id: metadata.sourceProcessId,
    create_new_version: true,
  }
}

export function buildArtifactUploadRequest(
  artifact: ProcessModelDetail,
  graph: ProcessGraph | null,
  metadata: DraftMetadata,
): UploadRequest | string {
  if (!metadata.title.trim()) return 'Enter a process name.'
  if (!metadata.description.trim()) return 'Enter a description.'
  return {
    format: graph ? 'process_graph_json' : artifact.source_representation.format,
    content: graph ? JSON.stringify(graph) : artifact.source_representation.content,
    notation: graph?.notation || artifact.notation,
    normalized_graph: graph,
    title: metadata.title.trim(),
    description: metadata.description.trim(),
    source_process_id: metadata.sourceProcessId,
    source_version_id: artifact.process_id,
    edit_summary: metadata.editSummary,
    create_new_version: true,
  }
}
