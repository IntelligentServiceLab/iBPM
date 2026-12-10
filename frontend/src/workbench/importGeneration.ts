import { isOptimizeResponse } from '../api/client'
import type { OptimizeResponse } from './types'

export interface ImportedGeneration {
  response: OptimizeResponse
  filename: string
  checksum: string
  applied: boolean
}

export function parseGenerationResult(text: string): OptimizeResponse {
  let value: unknown
  try { value = JSON.parse(text) } catch { throw new Error('The generation result is not valid JSON. Your canvas has been kept.') }
  if (!isOptimizeResponse(value) || value.status === 'recommendation') {
    throw new Error('Choose a generation response.json file, not a summary, Plan or training record.')
  }
  if (!value.query.trim() || value.query.length > 4000
    || [value.model, value.error_code, value.narrative].some(v => v != null && typeof v !== 'string')
    || (value.validation_status != null && !['not_run', 'passed', 'failed'].includes(value.validation_status))) {
    throw new Error('The generation result contains invalid metadata. Your canvas has been kept.')
  }
  for (const usage of [value.usage, value.suggestion?.usage]) {
    if (usage == null) continue
    if (typeof usage !== 'object' || Array.isArray(usage)
      || ['latency_ms', 'prompt_tokens', 'completion_tokens', 'total_tokens'].some(k => {
        const count = usage[k as keyof typeof usage]
        return count != null && (!Number.isInteger(count) || count < 0)
      })) throw new Error('The generation result contains invalid usage metadata. Your canvas has been kept.')
  }
  if (value.status === 'generated') {
    const suggestion = value.suggestion
    if (value.validation_status !== 'passed' || suggestion?.validation_status !== 'passed' || !suggestion) {
      throw new Error('The result does not report passed server validation. Your canvas has been kept.')
    }
    const xml = suggestion.editor_representation?.format === 'bpmn_xml'
      ? suggestion.editor_representation.content : suggestion.format === 'bpmn_xml' ? suggestion.content : null
    if (typeof xml !== 'string' || !xml.trim()) throw new Error('The result has no complete BPMN. Your canvas has been kept.')
  }
  return value
}
