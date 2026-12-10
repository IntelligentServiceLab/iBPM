import { httpWorkbenchRepository } from '../api/client'
import { EMPTY_BPMN_XML } from './defaultXml'
import type {
  AssistantRequest,
  AssistantResponse,
  DotToBpmnResponse,
  OptimizeRequest,
  OptimizeResponse,
  ProcessModelDetail,
  UploadRequest,
  UploadResponse,
} from './types'

export interface WorkbenchRepository {
  assist(request: AssistantRequest): Promise<AssistantResponse>
  getProcessModel(processId: string, versionId?: string, snapshotId?: string): Promise<ProcessModelDetail>
  optimize(request: OptimizeRequest): Promise<OptimizeResponse>
  convertDot(filename: string, content: string): Promise<DotToBpmnResponse>
  publish(request: UploadRequest): Promise<UploadResponse>
}

const MOCK_DOT = `digraph process {
  START_NODE [shape=circle]
  "Review invoice" [shape=box]
  END_NODE [shape=doublecircle]
  START_NODE -> "Review invoice"
  "Review invoice" -> END_NODE
}`

const mockConversion = (filename: string, content: string): DotToBpmnResponse => ({
  filename,
  source_representation: { format: 'dot', content },
  editor_representation: { format: 'bpmn_xml', content: EMPTY_BPMN_XML },
  conversion: {
    status: 'passed',
    adapter: 'dot_to_bpmn_v2',
    semantic_validation_status: 'passed',
    source_checksum: 'mock-checksum',
    id_mapping: {},
    warnings: [],
    issues: [],
    diagnostics: [],
    node_count: 3,
    edge_count: 2,
  },
})

export const mockWorkbenchRepository: WorkbenchRepository = {
  async assist(request) {
    await new Promise((resolve) => window.setTimeout(resolve, 80))
    if (/no match|zzzxxyy/i.test(request.query)) {
      return {
        query: request.query,
        status: 'no_effective_candidate',
        provider: 'deterministic_mock',
        strategy_used: 'recommendation_first',
        candidates: [],
        decision: {
          calibration_status: 'uncalibrated',
          acceptance_confidence: null,
          requires_user_confirmation: true,
          fallback_reason: 'no_demo_match',
        },
      }
    }
    return {
      query: request.query,
      status: 'recommended',
      provider: 'deterministic_mock',
      strategy_used: 'recommendation_first',
      candidates: [{
        process_id: 'accounts_receivable_process_0.gv',
        rank: 1,
        score: 0.67,
        provider: 'deterministic_mock',
        score_semantics: 'deterministic_fixture',
        description: 'Accounts receivable invoicing and payment workflow.',
        source: 'repository',
        editability: 'preview_only',
        notation: 'workflow_graph',
        notation_confidence: 1,
        source_format: 'dot',
        capabilities: { preview: true, edit: false, export: ['dot'] },
        detail_url: '/v1/process-models/accounts_receivable_process_0.gv',
      }],
      decision: {
        best_score: 0.67,
        calibration_status: 'uncalibrated',
        acceptance_confidence: null,
        requires_user_confirmation: true,
      },
    }
  },
  async getProcessModel(processId) {
    const converted = mockConversion(processId, MOCK_DOT)
    return {
      process_id: processId,
      notation: 'workflow_graph',
      notation_confidence: 1,
      source_representation: converted.source_representation,
      preview_representation: converted.source_representation,
      editor_representation: converted.editor_representation,
      conversion: converted.conversion,
      capabilities: {
        preview: true,
        edit: true,
        export: ['bpmn_xml', 'dot'],
        visual_export: ['svg', 'png'],
        source_export: ['bpmn_xml', 'dot'],
      },
      checksum_sha256: 'mock-checksum',
      source_immutable: true,
    }
  },
  async optimize() {
    return {
      query: 'generate',
      status: 'generation_not_configured',
      fallback_reason: 'No generation provider is configured.',
    }
  },
  async convertDot(filename, content) {
    if (!/^\s*(?:strict\s+)?digraph\b/i.test(content)) {
      return {
        ...mockConversion(filename, content),
        editor_representation: null,
        conversion: {
          ...mockConversion(filename, content).conversion,
          status: 'failed',
          issues: [{ code: 'invalid_dot', message: 'Invalid DOT syntax.' }],
        },
      }
    }
    return mockConversion(filename, content)
  },
  async publish() {
    return { process_id: 'unused', status: 'published', created_at: new Date().toISOString() }
  },
}

// Interactive sessions always use the real API and its configured threshold.
// The exported mock remains available only to isolated unit tests.
export const workbenchRepository: WorkbenchRepository = httpWorkbenchRepository
