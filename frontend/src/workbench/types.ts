export type BpmnElementType =
  | 'startEvent'
  | 'intermediateEvent'
  | 'endEvent'
  | 'task'
  | 'userTask'
  | 'serviceTask'
  | 'manualTask'
  | 'subprocess'
  | 'exclusiveGateway'
  | 'parallelGateway'
  | 'inclusiveGateway'
  | 'participant'
  | 'dataObjectReference'
  | 'dataStoreReference'
  | 'textAnnotation'
  | 'group'

export type ProcessNotation = 'workflow_graph' | 'bpmn' | 'petri_net' | 'unknown'
export type TargetNotation = 'auto' | Exclude<ProcessNotation, 'unknown'>
export type CanonicalProcessFormat = 'dot' | 'bpmn_xml' | 'pnml' | 'process_graph_json'
export type ProcessNodeKind =
  | 'start_event'
  | 'end_event'
  | 'activity'
  | 'and_gateway'
  | 'or_gateway'
  | 'xor_gateway'
  | 'sub_process'
  | 'place'
  | 'transition'
  | 'unknown'

export interface ProcessRepresentation {
  format: CanonicalProcessFormat
  content: string
}

export interface ProcessCapabilities {
  preview: boolean
  edit: boolean
  export: CanonicalProcessFormat[]
  visual_export?: Array<'svg' | 'png'>
  source_export?: CanonicalProcessFormat[]
}

export interface DotConversionIssue {
  code: string
  message: string
  node_id?: string | null
}

export interface DotConversionDiagnostic {
  code: string
  severity: 'warning' | 'error'
  message: string
  source_element_ids: string[]
  derived_element_ids: string[]
}

export interface DotToBpmnReport {
  status: 'passed' | 'failed'
  adapter: 'dot_to_bpmn_v1' | 'dot_to_bpmn_v2'
  semantic_validation_status: 'passed' | 'passed_with_warnings' | 'failed'
  source_checksum: string
  id_mapping: Record<string, string>
  warnings: DotConversionIssue[]
  issues: DotConversionIssue[]
  diagnostics: DotConversionDiagnostic[]
  node_count: number
  edge_count: number
}

export interface ProcessGraphNode {
  id: string
  kind: ProcessNodeKind
  label?: string | null
  attributes?: Record<string, string | number | boolean | null>
  scope_id?: string | null
  lane_id?: string | null
}

export interface ProcessGraphEdge {
  id: string
  source: string
  target: string
  kind?: string
  label?: string | null
  condition?: string | null
  is_default?: boolean
}

export interface ProcessGraphBlock {
  id: string
  kind: 'xor' | 'and' | 'or' | 'loop'
  scope_id?: string | null
  entry_id: string
  exit_id: string
  member_node_ids: string[]
  return_edge_id?: string | null
  exit_edge_id?: string | null
}

export interface ProcessGraphLane {
  id: string
  name: string
}

export interface ProcessGraphGroup {
  id: string
  label?: string | null
  node_ids: string[]
}

export interface ProcessGraph {
  schema_version: '1.0' | '1.1'
  notation: ProcessNotation
  nodes: ProcessGraphNode[]
  edges: ProcessGraphEdge[]
  groups: ProcessGraphGroup[]
  blocks?: ProcessGraphBlock[]
  lanes?: ProcessGraphLane[]
  metadata: {
    title?: string | null
    source_process_id?: string | null
    version?: string | null
    provenance?: Record<string, string | number | boolean | null>
  }
}

export interface ProcessDraft {
  notation: ProcessNotation
  representation: ProcessRepresentation
  normalized_graph?: ProcessGraph | null
}

export interface ProcessArtifact {
  process_id: string
  notation: ProcessNotation
  notation_confidence: number
  source_representation: ProcessRepresentation
  capabilities: ProcessCapabilities
}

export interface ProcessModelDetail extends ProcessArtifact {
  snapshot_id?: string | null
  library_id?: string | null
  version_id?: string | null
  title?: string | null
  description?: string | null
  description_source?: 'manual' | 'model' | 'import_metadata' | null
    indexed?: boolean | null
  preview_representation?: ProcessRepresentation | null
  preview_error?: string | null
  editor_representation?: ProcessRepresentation | null
  conversion?: DotToBpmnReport | null
  checksum_sha256: string
  source_immutable: true
}

export interface DraftMetadata {
  title: string
  description: string
  sourceProcessId?: string
  editSummary?: string
}

export interface SessionMessage {
  id: string
  role: 'user' | 'assistant' | 'system'
  content: string
  createdAt: string
  generationQuery?: string
}

export interface PendingSuggestion {
  narrative: string
  representation: GeneratedSuggestion
}

export type AssistantIntent = 'discover' | 'modify'
export type AssistantStrategy = 'recommendation_first' | 'generation_only'
export type CandidateEditability = 'editable' | 'preview_only'

export interface AssistantCandidate {
  process_id: string
  version_id?: string | null
  snapshot_id?: string | null
  title?: string | null
  score: number
  rank?: number | null
  provider?: string | null
  score_semantics?: string | null
  description?: string | null
  source: 'repository' | 'generated'
  representation?: ProcessRepresentation | null
  editor_representation?: ProcessRepresentation | null
  editability: CandidateEditability
  notation: ProcessNotation
  notation_confidence: number
  source_format?: CanonicalProcessFormat | null
  capabilities: ProcessCapabilities
  detail_url?: string | null
}

export type UploadState = 'idle' | 'confirming' | 'uploading' | 'success' | 'error'

export interface WorkbenchState {
  originalRecommendation: {
    processId: string
    description?: string | null
    representation?: ProcessRepresentation
  } | null
  currentDraft: {
    representation: ProcessRepresentation
    dirty: boolean
    metadata: DraftMetadata
  }
  selectedElement: string | null
  sessionMessages: SessionMessage[]
  pendingSuggestion: PendingSuggestion | null
  uploadState: UploadState
  panel: 'palette' | 'canvas' | 'session'
}

export interface OptimizeRequest {
  query: string
  explicitUserAction: true
  draft?: ProcessRepresentation
  sessionMessages: SessionMessage[]
  candidates?: Array<{
    process_id: string
    score: number
    description?: string | null
    source: 'repository' | 'generated'
    representation?: ProcessRepresentation | null
  }>
}

export interface AssistantRequest {
  query: string
  intent: AssistantIntent
  strategy: AssistantStrategy
  draft?: ProcessRepresentation | ProcessDraft | null
  targetNotation?: TargetNotation
  acceptedFormats?: CanonicalProcessFormat[]
  selectedElementIds: string[]
  sessionMessages: SessionMessage[]
  topK?: number
}

export interface GenerationProvenance {
  provider: string
  model: string
  endpoint?: string | null
}

export interface ProcessGraphValidationResult {
  status: 'passed' | 'failed'
  issues: Array<{ code: string; message: string; path?: string | null }>
}

export interface GeneratedSuggestion {
  format: CanonicalProcessFormat
  content?: string | null
  graph?: ProcessGraph | null
  editor_representation?: ProcessRepresentation | null
  target_notation: ProcessNotation
  provenance: GenerationProvenance
  usage?: { prompt_tokens?: number | null; completion_tokens?: number | null; total_tokens?: number | null; latency_ms: number } | null
  validation_status: 'not_run' | 'passed' | 'failed'
  common_validation?: ProcessGraphValidationResult | null
  notation_validation?: ProcessGraphValidationResult | null
}

export interface OptimizeResponse {
  recovery?: { request_id: string; normalized: boolean; rules: string[]; correction_requested: boolean; upstream_calls: number; final_stage: string; error_code?: string | null } | null
  query: string
  model?: string | null
  status: 'recommendation' | 'generated' | 'generation_not_configured' | 'generation_failed' | 'not_configured'
  narrative?: string | null
  suggestion?: GeneratedSuggestion | null
  fallback_reason?: string | null
  error_code?: string | null
  usage?: GeneratedSuggestion['usage']
  validation_status?: 'not_run' | 'passed' | 'failed'
}

export interface AssistantDecision {
  best_score?: number | null
  match_threshold?: number | null
  decision_source?: string | null
  calibration_status?: string
  acceptance_confidence?: number | null
  requires_user_confirmation?: boolean
  fallback_reason?: string | null
}

export interface AssistantResponse {
  query: string
  status:
    | 'recommended'
    | 'low_match'
    | 'empty_candidates'
    | 'no_effective_candidate'
    | 'generated'
    | 'recommendation_unavailable'
    | 'generation_not_configured'
    | 'generation_failed'
  strategy_used: AssistantStrategy
  provider?: string | null
  candidates: AssistantCandidate[]
  suggestion?: GeneratedSuggestion | null
  decision: AssistantDecision
}

export interface DotToBpmnResponse {
  filename: string
  source_representation: ProcessRepresentation
  editor_representation?: ProcessRepresentation | null
  conversion: DotToBpmnReport
}

export type ConversationPhase =
  | 'empty'
  | 'searching'
  | 'result_ready'
  | 'low_match'
  | 'editing'
  | 'no_match'
  | 'conversion_failed'
  | 'request_failed'

export interface UploadRequest {
  library_id?: string
  process_id?: string
  expected_version_id?: string
  format: CanonicalProcessFormat
  content: string
  notation: ProcessNotation
  normalized_graph?: ProcessGraph | null
  title: string
  description: string
  source_process_id?: string
  edit_summary?: string
  source_version_id?: string
  create_new_version: true
}

export interface UploadResponse {
  library_id?: string | null
  version_id?: string | null
  checksum_sha256?: string | null
    indexed?: boolean
  process_id: string
  status: 'published'
  created_at: string
}

export type ReviewStatus = 'pending_review' | 'changes_requested' | 'published'

export interface ReviewSubmission extends UploadRequest {
  submitted_at?: string
}

export interface ReviewRecord {
  review_id: string
  status: ReviewStatus
  submission: ReviewSubmission
  reviewer_comment?: string
  publication?: UploadResponse
  created_at: string
  updated_at: string
}
