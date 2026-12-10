import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { httpWorkbenchRepository } from './client'
import { EMPTY_BPMN_XML } from '../workbench/defaultXml'

const fetchMock = vi.fn()

describe('httpWorkbenchRepository', () => {
  beforeEach(() => {
    fetchMock.mockReset()
    vi.stubGlobal('fetch', fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('maps unified assistant context to the backend snake-case contract', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      json: vi.fn().mockResolvedValue({
        query: '优化审批节点',
        status: 'generation_not_configured',
        strategy_used: 'generation_only',
        candidates: [],
        suggestion: null,
        decision: { best_score: null, match_threshold: 0.8, fallback_reason: 'generation_not_configured' },
      }),
    })

    await httpWorkbenchRepository.assist({
      query: '优化审批节点',
      intent: 'modify',
      strategy: 'generation_only',
      draft: { format: 'bpmn_xml', content: EMPTY_BPMN_XML },
      selectedElementIds: ['Task_1'],
      sessionMessages: [{ id: 'message-1', role: 'user', content: '增加复核', createdAt: '2026-08-02T00:00:00Z' }],
      topK: 3,
      targetNotation: 'petri_net',
      acceptedFormats: ['process_graph_json', 'pnml'],
    })

    const [path, init] = fetchMock.mock.calls[0]
    const payload = JSON.parse(init.body as string)
    expect(path).toContain('/v1/process-assistant')
    expect(payload).toMatchObject({
      intent: 'modify',
      strategy: 'generation_only',
      selected_element_ids: ['Task_1'],
      session_messages: [{ role: 'user', content: '增加复核' }],
      top_k: 3,
      target_notation: 'petri_net',
      accepted_formats: ['process_graph_json', 'pnml'],
    })
    expect(payload).not.toHaveProperty('selectedElementIds')
    expect(payload).not.toHaveProperty('sessionMessages')
  })

  it('loads repository representations only through the encoded detail route', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      json: vi.fn().mockResolvedValue({
        process_id: '采购 流程.gv', notation: 'workflow_graph', notation_confidence: 1,
        source_representation: { format: 'dot', content: 'digraph process {}' },
        capabilities: { preview: true, edit: false, export: ['dot'] },
        checksum_sha256: 'abc', source_immutable: true,
      }),
    })
    await httpWorkbenchRepository.getProcessModel('采购 流程.gv')
    expect(fetchMock.mock.calls[0][0]).toContain('/v1/process-models/%E9%87%87%E8%B4%AD%20%E6%B5%81%E7%A8%8B.gv')
  })

  it('rejects malformed unified assistant responses at the HTTP boundary', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      json: vi.fn().mockResolvedValue({ status: 'recommended', candidates: [] }),
    })

    await expect(httpWorkbenchRepository.assist({
      query: '查找采购流程',
      intent: 'discover',
      strategy: 'recommendation_first',
      selectedElementIds: [],
      sessionMessages: [],
    })).rejects.toThrow('process assistant returned an unsupported response')
  })

  it('maps current session context to the backend snake-case contract', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      json: vi.fn().mockResolvedValue({
        query: '增加财务复核',
        status: 'generation_not_configured',
        suggestion: null,
      }),
    })

    await httpWorkbenchRepository.optimize({
      query: '增加财务复核',
      explicitUserAction: true,
      draft: { format: 'bpmn_xml', content: EMPTY_BPMN_XML },
      sessionMessages: [
        {
          id: 'message-1',
          role: 'user',
          content: '增加财务复核',
          createdAt: '2026-08-02T00:00:00Z',
        },
      ],
    })

    const [, init] = fetchMock.mock.calls[0]
    const payload = JSON.parse(init.body as string)
    expect(payload).toMatchObject({
      query: '增加财务复核',
      session_messages: [{ role: 'user', content: '增加财务复核' }],
      candidates: [],
    })
    expect(payload).not.toHaveProperty('sessionMessages')
  })

  it('rejects malformed generation suggestions at the HTTP boundary', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      json: vi.fn().mockResolvedValue({
        query: '生成流程',
        status: 'generated',
        suggestion: { format: 'bpmn_xml', content: '<definitions />' },
      }),
    })

    await expect(
      httpWorkbenchRepository.optimize({
        query: '生成流程',
        explicitUserAction: true,
        draft: { format: 'bpmn_xml', content: EMPTY_BPMN_XML },
        sessionMessages: [],
      }),
    ).rejects.toThrow('generation service returned an unsupported response')
  })

  it('accepts a ProcessGraph suggestion with a derived BPMN editor representation', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      json: vi.fn().mockResolvedValue({
        query: '生成审批流程',
        status: 'generated',
        suggestion: {
          format: 'process_graph_json',
          graph: {
            schema_version: '1.0', notation: 'workflow_graph',
            nodes: [{ id: 'start', kind: 'start_event' }, { id: 'end', kind: 'end_event' }],
            edges: [{ id: 'flow', source: 'start', target: 'end', kind: 'sequence' }],
            groups: [], metadata: {},
          },
          editor_representation: { format: 'bpmn_xml', content: EMPTY_BPMN_XML },
          target_notation: 'workflow_graph',
          provenance: { provider: 'fake', model: 'fake-model' },
          validation_status: 'passed',
        },
      }),
    })

    const response = await httpWorkbenchRepository.optimize({
      query: '生成审批流程',
      explicitUserAction: true,
      draft: { format: 'bpmn_xml', content: EMPTY_BPMN_XML },
      sessionMessages: [],
    })
    expect(response.suggestion?.format).toBe('process_graph_json')
    expect(response.suggestion?.editor_representation?.content).toBe(EMPTY_BPMN_XML)
  })

  it('accepts an explicit ProcessGraph adaptation failure without importable BPMN', async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      json: vi.fn().mockResolvedValue({
        query: '生成并行流程',
        status: 'generation_failed',
        fallback_reason: 'ProcessGraph adaptation failed (unsupported_gateway)',
        suggestion: {
          format: 'process_graph_json',
          graph: {
            schema_version: '1.0', notation: 'workflow_graph',
            nodes: [], edges: [], groups: [], metadata: {},
          },
          editor_representation: null,
          target_notation: 'workflow_graph',
          provenance: { provider: 'fake', model: 'fake-model' },
          validation_status: 'passed',
        },
      }),
    })

    const response = await httpWorkbenchRepository.optimize({
      query: '生成并行流程',
      explicitUserAction: true,
      draft: { format: 'bpmn_xml', content: EMPTY_BPMN_XML },
      sessionMessages: [],
    })
    expect(response.status).toBe('generation_failed')
    expect(response.suggestion?.editor_representation).toBeNull()
  })
})
