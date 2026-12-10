import { describe, expect, it } from 'vitest'
import { mockWorkbenchRepository } from './repository'

describe('mock functional-demo repository', () => {
  it('returns one truthful demo repository candidate', async () => {
    const response = await mockWorkbenchRepository.assist({ query: 'accounts receivable', intent: 'discover', strategy: 'recommendation_first', selectedElementIds: [], sessionMessages: [], topK: 1 })
    expect(response.status).toBe('recommended')
    expect(response.provider).toBe('deterministic_mock')
    expect(response.candidates).toHaveLength(1)
    expect(response.candidates[0].score_semantics).toBe('deterministic_fixture')
  })

  it('returns no effective candidate instead of invoking generation', async () => {
    const response = await mockWorkbenchRepository.assist({ query: 'zzzxxyy no match', intent: 'discover', strategy: 'recommendation_first', selectedElementIds: [], sessionMessages: [] })
    expect(response.status).toBe('no_effective_candidate')
    expect(response.suggestion).toBeUndefined()
  })

  it('converts a single DOT file without publishing it', async () => {
    const response = await mockWorkbenchRepository.convertDot('custom.gv', 'digraph { START_NODE -> END_NODE }')
    expect(response.conversion.status).toBe('passed')
    expect(response.editor_representation?.format).toBe('bpmn_xml')
  })
})
