import type {
  AssistantRequest,
  AssistantResponse,
  DotToBpmnResponse,
  OptimizeRequest,
  OptimizeResponse,
  ProcessModelDetail,
  UploadRequest,
  UploadResponse,
} from '../workbench/types'
import { authHeaders, checkSession, trackRequest } from '../auth/transport'

export class ApiError extends Error {
  readonly status?: number

  constructor(message: string, status?: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

const apiBaseUrl = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')

export async function requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const controller = new AbortController()
  const untrack = trackRequest(() => controller.abort())
  const timeoutMs = path === '/v1/generations' ? 330_000
    : path === '/v1/process-assistant' ? 180_000 : 30_000
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs)

  try {
    const response = await fetch(`${apiBaseUrl}${path}`, {
      ...init,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...authHeaders(init.method || 'GET'), ...init.headers },
      signal: controller.signal,
    })
    const payload = (await response.json().catch(() => null)) as { detail?: string } | null
    if (!response.ok) {
      checkSession(response.status)
      throw new ApiError(payload?.detail || `The service is temporarily unavailable (${response.status}).`, response.status)
    }
    return payload as T
  } catch (error) {
    if (error instanceof ApiError) throw error
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new ApiError('The request timed out. Try again.')
    }
    throw new ApiError('iBPM could not reach the local API. Check that the backend is running.')
  } finally {
    window.clearTimeout(timeout)
    untrack()
  }
}

export function isOptimizeResponse(value: unknown): value is OptimizeResponse {
  if (!value || typeof value !== 'object') return false
  const response = value as OptimizeResponse
  const validStatuses = new Set([
    'recommendation',
    'generated',
    'generation_not_configured',
    'generation_failed',
    'not_configured',
  ])
  if (typeof response.query !== 'string' || !validStatuses.has(response.status)) return false
  if (response.suggestion == null) return true
  const hasProvider =
    typeof response.suggestion.provenance?.provider === 'string' &&
    typeof response.suggestion.provenance?.model === 'string'
  const hasValidation = ['not_run', 'passed', 'failed'].includes(response.suggestion.validation_status)
  const hasDirectBpmn =
    response.suggestion.format === 'bpmn_xml' &&
    typeof response.suggestion.content === 'string'
  const hasAdaptedBpmn =
    response.suggestion.format === 'process_graph_json' &&
    typeof response.suggestion.graph === 'object' &&
    response.suggestion.graph !== null &&
    response.suggestion.editor_representation?.format === 'bpmn_xml' &&
    typeof response.suggestion.editor_representation.content === 'string'
  if (response.status === 'generation_failed') return hasProvider && hasValidation
  return (
    hasProvider &&
    hasValidation &&
    (hasDirectBpmn || hasAdaptedBpmn)
  )
}

function isAssistantResponse(value: unknown): value is AssistantResponse {
  if (!value || typeof value !== 'object') return false
  const response = value as AssistantResponse
  const statuses = new Set([
    'recommended',
    'low_match',
    'empty_candidates',
    'no_effective_candidate',
    'generated',
    'recommendation_unavailable',
    'generation_not_configured',
    'generation_failed',
  ])
  return (
    typeof response.query === 'string' &&
    statuses.has(response.status) &&
    (response.strategy_used === 'recommendation_first' || response.strategy_used === 'generation_only') &&
    Array.isArray(response.candidates) &&
    typeof response.decision === 'object'
  )
}

export const httpWorkbenchRepository = {
  async assist(request: AssistantRequest): Promise<AssistantResponse> {
    const response = await requestJson<unknown>('/v1/process-assistant', {
      method: 'POST',
      body: JSON.stringify({
        query: request.query,
        intent: request.intent,
        strategy: request.strategy,
        draft: request.draft,
        target_notation: request.targetNotation || 'auto',
        accepted_formats: request.acceptedFormats || ['process_graph_json', 'dot'],
        selected_element_ids: request.selectedElementIds,
        session_messages: request.sessionMessages.map(({ role, content }) => ({ role, content })),
        top_k: request.topK || 5,
      }),
    })
    if (!isAssistantResponse(response)) throw new ApiError('The process assistant returned an unsupported response.')
    return response
  },
  async getProcessModel(processId: string, versionId?: string, snapshotId?: string): Promise<ProcessModelDetail> {
    const params = new URLSearchParams()
    if (versionId) params.set('version_id',versionId)
    if (snapshotId) params.set('snapshot_id',snapshotId)
    return requestJson<ProcessModelDetail>(`/v1/process-models/${encodeURIComponent(processId)}${params.size ? `?${params}` : ''}`)
  },
  async convertDot(filename: string, content: string): Promise<DotToBpmnResponse> {
    return requestJson<DotToBpmnResponse>('/v1/conversions/dot-to-bpmn', {
      method: 'POST',
      body: JSON.stringify({ filename, content }),
    })
  },
  async optimize(request: OptimizeRequest): Promise<OptimizeResponse> {
    const response = await requestJson<unknown>('/v1/generations', {
      method: 'POST',
      body: JSON.stringify({
        query: request.query,
        explicit_user_action: request.explicitUserAction,
        draft: request.draft,
        session_messages: request.sessionMessages.map(({ role, content }) => ({ role, content })),
        candidates: request.candidates || [],
      }),
    })
    if (!isOptimizeResponse(response)) throw new ApiError('The generation service returned an unsupported response.')
    return response
  },
  async publish(request: UploadRequest): Promise<UploadResponse> {
    return requestJson<UploadResponse>('/v1/process-models', {
      method: 'POST',
      body: JSON.stringify(request),
    })
  },
}
