import type { CanonicalProcessFormat, ProcessNotation } from './types'

export const notationLabel = (notation: ProcessNotation): string => ({
  workflow_graph: 'Workflow graph',
  bpmn: 'BPMN',
  petri_net: 'Petri net',
  unknown: 'Unknown notation',
})[notation]

export const formatLabel = (format: CanonicalProcessFormat): string => ({
  dot: 'DOT',
  bpmn_xml: 'BPMN XML',
  pnml: 'PNML',
  process_graph_json: 'ProcessGraph JSON',
})[format]
