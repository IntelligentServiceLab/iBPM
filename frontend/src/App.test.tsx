import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { forwardRef, useImperativeHandle } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App'
import { validateGeneratedBpmn } from './workbench/validateGeneratedBpmn'
import { EMPTY_BPMN_XML } from './workbench/defaultXml'
import type { WorkbenchRepository } from './workbench/repository'
import { libraryClient } from './library/client'
import { AccountContext } from './auth/context'

const startCreateMock = vi.fn()
const testCrypto = { randomUUID: () => `test-${Math.random()}`, subtle: { digest: async () => new ArrayBuffer(32) } }
vi.mock('./workbench/validateGeneratedBpmn', () => ({ validateGeneratedBpmn: vi.fn().mockResolvedValue(undefined) }))
vi.mock('./workbench/BpmnCanvas', () => ({
  default: forwardRef((props: {
    onXmlChange: (xml: string) => void
    onSelectionChange: (elements: Array<{ id: string; type: string; label?: string }>) => void
    onElementContextMenu: (element: { id: string; type: string; label?: string }) => void
  }, ref) => {
    useImperativeHandle(ref, () => ({
      startCreate: startCreateMock,
      activateHand: vi.fn(), activateLasso: vi.fn(), activateSpace: vi.fn(),
      activateGlobalConnect: vi.fn(), connectSelected: vi.fn(), deleteSelected: vi.fn(),
      renameSelected: vi.fn(), undo: vi.fn(), redo: vi.fn(), fitViewport: vi.fn(),
      zoomIn: vi.fn(), zoomOut: vi.fn(),
      saveXml: vi.fn().mockResolvedValue(EMPTY_BPMN_XML),
      saveSvg: vi.fn().mockResolvedValue('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="60" />'),
    }))
    const task = { id: 'Task_1', type: 'bpmn:Task', label: 'Review request' }
    return <div data-testid="bpmn-canvas">
      <button onClick={() => props.onXmlChange(`${EMPTY_BPMN_XML}\n<!-- edited -->`)}>Simulate edit</button>
      <button onClick={() => props.onSelectionChange([task])}>Simulate left select</button>
      <button onContextMenu={(event) => { event.preventDefault(); props.onElementContextMenu(task) }}>Simulate right click</button>
    </div>
  }),
}))

beforeEach(() => { vi.spyOn(libraryClient, 'baselineCapabilities').mockResolvedValue({ library_id: 'baseline', enabled: false }) })
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const detail = {
  process_id: 'accounts_receivable_process_0.gv',
  notation: 'workflow_graph' as const,
  notation_confidence: 1,
  source_representation: { format: 'dot' as const, content: 'digraph { START_NODE -> END_NODE }' },
  preview_representation: { format: 'dot' as const, content: 'digraph { START_NODE -> END_NODE }' },
  editor_representation: { format: 'bpmn_xml' as const, content: EMPTY_BPMN_XML },
  conversion: {
    status: 'passed' as const, adapter: 'dot_to_bpmn_v2' as const,
    semantic_validation_status: 'passed' as const, source_checksum: 'abc',
    id_mapping: {}, warnings: [], issues: [], diagnostics: [], node_count: 2, edge_count: 1,
  },
  capabilities: { preview: true, edit: true, export: ['bpmn_xml' as const, 'dot' as const], visual_export: ['svg' as const, 'png' as const], source_export: ['bpmn_xml' as const, 'dot' as const] },
  checksum_sha256: 'abc', source_immutable: true as const,
}

const noResultResponse = {
  query: 'none', status: 'no_effective_candidate' as const, provider: 'deterministic_mock',
  strategy_used: 'recommendation_first' as const, candidates: [],
  decision: { calibration_status: 'uncalibrated' },
}

const generatedResponse = {
  query: 'none', status: 'generated' as const, validation_status: 'passed' as const,
  suggestion: {
    format: 'bpmn_xml' as const,
    content: EMPTY_BPMN_XML,
    target_notation: 'bpmn' as const,
    provenance: { provider: 'deterministic_mock', model: 'fixed_bpmn_fixture_v1' },
    validation_status: 'passed' as const,
  },
}

const adaptedGraphResponse = {
  query: 'none', status: 'generated' as const, validation_status: 'passed' as const,
  suggestion: {
    format: 'process_graph_json' as const,
    graph: {
      schema_version: '1.0' as const, notation: 'workflow_graph' as const,
      nodes: [{ id: 'start', kind: 'start_event' as const }, { id: 'end', kind: 'end_event' as const }],
      edges: [{ id: 'flow', source: 'start', target: 'end', kind: 'sequence' }],
      groups: [], metadata: {},
    },
    editor_representation: { format: 'bpmn_xml' as const, content: EMPTY_BPMN_XML },
    target_notation: 'workflow_graph' as const,
    provenance: { provider: 'fake-provider', model: 'fake-model' },
    validation_status: 'passed' as const,
  },
}

function createWorkbench(overrides: Partial<WorkbenchRepository> = {}): WorkbenchRepository {
  return {
    assist: vi.fn().mockResolvedValue({
      query: 'accounts receivable invoicing', status: 'recommended', provider: 'demo_repository',
      strategy_used: 'recommendation_first', suggestion: null,
      candidates: [{
        process_id: detail.process_id, rank: 1, score: 1, provider: 'demo_repository',
        score_semantics: 'demo_lexical_rank', source: 'repository', editability: 'preview_only',
        notation: 'workflow_graph', notation_confidence: 1, source_format: 'dot',
        capabilities: { preview: true, edit: false, export: ['dot'] },
      }],
      decision: { best_score: 1, match_threshold: 0.8, calibration_status: 'not_applicable_demo', acceptance_confidence: null, requires_user_confirmation: true },
    }),
    getProcessModel: vi.fn().mockResolvedValue(detail),
    optimize: vi.fn().mockResolvedValue({
      query: 'generate', status: 'generation_not_configured', fallback_reason: 'not configured',
    }),
    convertDot: vi.fn().mockResolvedValue({
      filename: 'custom.gv', source_representation: detail.source_representation,
      editor_representation: detail.editor_representation, conversion: detail.conversion,
    }),
    publish: vi.fn().mockResolvedValue({ process_id: 'unused', status: 'published', created_at: '' }),
    ...overrides,
  }
}

async function search(workbench: WorkbenchRepository, query = 'accounts receivable invoicing') {
  render(<App workbench={workbench} />)
  fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: query } })
  fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
  await screen.findByTestId('bpmn-canvas')
}

async function latestGenerationButton() {
  await waitFor(() => expect(screen.getByRole('button', { name: /^Send/ })).toBeEnabled())
  return (await screen.findAllByRole('button', { name: 'Switch to Generate' })).at(-1)!
}

describe('iBPM functional demo', () => {
  it('validates the private save inline and dismisses the success notice after four seconds', async () => {
    const workbench = createWorkbench()
    render(<AccountContext.Provider value={{ user: { user_id: 'alice', username: 'alice', imports_enabled: false }, logout: async () => {} }}>
      <App workbench={workbench} />
    </AccountContext.Provider>)
    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'Accounts receivable' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    await screen.findByTestId('bpmn-canvas')
    fireEvent.click(screen.getByRole('button', { name: 'Save to my processes' }))
    const title = screen.getByLabelText('Process name')
    fireEvent.change(title, { target: { value: '   ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save private process' }))
    expect(title).toHaveFocus()
    expect(title).toHaveAccessibleDescription('Enter a process name.')
    expect(workbench.publish).not.toHaveBeenCalled()
    fireEvent.change(title, { target: { value: 'Accounts receivable workflow' } })
    expect(screen.getByLabelText('Description (optional)')).not.toBeRequired()
    vi.useFakeTimers()
    try {
      await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save private process' })) })
      expect(workbench.publish).toHaveBeenCalledWith(expect.objectContaining({ description: '' }))
      expect(screen.getByText('Saved to My processes.')).toBeVisible()
      act(() => { vi.advanceTimersByTime(3999) })
      expect(screen.getByText('Saved to My processes.')).toBeVisible()
      act(() => { vi.advanceTimersByTime(1) })
      expect(screen.queryByText('Saved to My processes.')).not.toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })
  it('starts the experimental build in generation mode and displays review guidance', async () => {
    vi.stubEnv('VITE_GENERATION_EXPERIMENT', 'true')
    try {
      const workbench = createWorkbench({ optimize: vi.fn().mockResolvedValue({
        ...generatedResponse, narrative: 'Experimental complex flow. Review conditions and subprocess scope.',
      }) })
      render(<App workbench={workbench} />)
      expect(screen.getByText('Experimental generation · Review required')).toBeInTheDocument()
      fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'generate a process' } })
      fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
      expect(await screen.findByText('Generated process loaded')).toBeInTheDocument()
      expect(screen.queryByText('Experimental complex flow. Review conditions and subprocess scope.')).not.toBeInTheDocument()
      expect(screen.getByText('Generated diagrams are editable drafts. Review and refine the business logic.')).toBeInTheDocument()
      expect(workbench.assist).not.toHaveBeenCalled()
      expect(workbench.optimize).toHaveBeenCalledTimes(1)
    } finally {
      vi.unstubAllEnvs()
    }
  })

  it.each([
    ['provider_connection', 'Cannot connect to the generation service.'],
    ['provider_service_error', 'The generation API returned an error.'],
    ['provider_error', 'The generation request failed.'],
  ])('explains generation failure %s without retrying', async (errorCode, message) => {
    vi.stubEnv('VITE_GENERATION_EXPERIMENT', 'true')
    try {
      const optimize = vi.fn().mockResolvedValue({ query: 'test', status: 'generation_failed', error_code: errorCode })
      render(<App workbench={createWorkbench({ optimize })} />)
      fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'test' } })
      fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
      expect(await screen.findByRole('alert')).toHaveTextContent(message)
      expect(optimize).toHaveBeenCalledTimes(1)
    } finally { vi.unstubAllEnvs() }
  })

  it('retains the canvas and explains truncated model output without another request', async () => {
    vi.stubEnv('VITE_GENERATION_EXPERIMENT', 'true')
    try {
      const optimize = vi.fn().mockResolvedValueOnce(generatedResponse).mockResolvedValueOnce({
        query: 'second', status: 'generation_failed', error_code: 'provider_truncated',
      })
      render(<App workbench={createWorkbench({ optimize })} />)
      const input = screen.getByLabelText('Business process requirement')
      fireEvent.change(input, { target: { value: 'first' } })
      fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
      await screen.findByTestId('bpmn-canvas')
      fireEvent.change(input, { target: { value: 'second' } })
      fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
      expect(await screen.findByRole('alert')).toHaveTextContent('No repair or automatic retry was made')
      expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
      expect(optimize).toHaveBeenCalledTimes(2)
    } finally {
      vi.unstubAllEnvs()
    }
  })
  it('opens with a compact composer and no empty modeling rail', () => {
    render(<App workbench={createWorkbench()} />)
    expect(screen.getByRole('heading', { name: 'Process Assistant' })).toBeInTheDocument()
    const assistantIcon = document.querySelector('.assistant-robot-icon')
    expect(assistantIcon).toHaveAttribute('aria-hidden', 'true')
    expect(assistantIcon).not.toHaveAttribute('role')
    expect(assistantIcon).toHaveAttribute('viewBox', '0 0 48 48')
    expect(assistantIcon).toHaveAttribute('focusable', 'false')
    expect(screen.queryByText('CURRENT PAGE SESSION')).not.toBeInTheDocument()
    expect(screen.getByText('Describe the business process you need.')).toBeInTheDocument()
    const composer = screen.getByLabelText('Business process requirement').closest('form')
    const inputRow = screen.getByLabelText('Business process requirement').closest('.composer-input-row')
    const mode = screen.getByRole('combobox', { name: 'Mode' })
    expect(composer).toContainElement(mode)
    expect(document.querySelector('.assistant-feed')?.nextElementSibling).toBe(composer)
    expect(mode).toHaveAttribute('aria-expanded', 'false')
    expect(mode).toHaveTextContent('Recommendation')
    fireEvent.click(mode)
    expect(mode).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('option', { name: 'Recommendation' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('option', { name: 'Generation' })).toHaveAttribute('aria-selected', 'false')
    expect(screen.getByRole('option', { name: 'Generation' })).toBeEnabled()
    expect(screen.queryByRole('radio')).not.toBeInTheDocument()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(mode).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByLabelText('Business process requirement')).toHaveAttribute('rows', '2')
    expect(screen.getByLabelText('Business process requirement')).toHaveAttribute('placeholder', 'Describe the process you need…')
    expect(inputRow).toContainElement(screen.getByRole('button', { name: 'Send' }))
    expect(screen.getByRole('button', { name: 'Accounts receivable invoicing' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Invoice and payment collection' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Lunar research approval' })).toBeInTheDocument()
    expect(screen.queryByText(/Each new message searches again/)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Tools' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Canvas' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Assistant' })).toBeInTheDocument()
    expect(screen.getByRole('separator', { name: 'Resize canvas and assistant panels' })).toHaveAttribute('aria-valuenow', '300')
    expect(document.querySelector('.tool-rail')).not.toBeInTheDocument()
    expect(screen.queryByTestId('bpmn-canvas')).not.toBeInTheDocument()
    expect(screen.queryByText('Runs with the demo repository—no API key required.')).not.toBeInTheDocument()
  })

  it('keeps Shift+Enter for a newline and submits the unchanged recommendation strategy with Enter', async () => {
    const workbench = createWorkbench()
    render(<App workbench={workbench} />)
    const input = screen.getByLabelText('Business process requirement')
    fireEvent.change(input, { target: { value: 'purchase order approval' } })

    fireEvent.keyDown(input, { key: 'Enter', shiftKey: true })
    expect(workbench.assist).not.toHaveBeenCalled()

    fireEvent.keyDown(input, { key: 'Enter' })
    await waitFor(() => expect(workbench.assist).toHaveBeenCalledWith(expect.objectContaining({
      query: 'purchase order approval',
      intent: 'discover',
      strategy: 'recommendation_first',
    })))
  })

  it('switches to generation locally and submits only one explicit generation request', async () => {
    const workbench = createWorkbench({ optimize: vi.fn().mockResolvedValue(generatedResponse) })
    render(<App workbench={workbench} />)
    fireEvent.click(screen.getByRole('combobox', { name: 'Mode' }))
    fireEvent.click(screen.getByRole('option', { name: 'Generation' }))
    expect(screen.getByRole('combobox', { name: 'Mode' })).toHaveTextContent('Generation')
    expect(workbench.assist).not.toHaveBeenCalled()
    expect(workbench.optimize).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'lunar research approval' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    await waitFor(() => expect(workbench.optimize).toHaveBeenCalledTimes(1))
    expect(workbench.optimize).toHaveBeenCalledWith(expect.objectContaining({
      query: 'lunar research approval', explicitUserAction: true, sessionMessages: [],
    }))
    expect(workbench.assist).not.toHaveBeenCalled()
    expect(await screen.findByText('Generated process loaded')).toBeInTheDocument()
  })

  it('keeps a dirty canvas and session when direct generation is cancelled', async () => {
    const workbench = createWorkbench()
    await search(workbench)
    fireEvent.click(screen.getByRole('button', { name: 'Simulate edit' }))
    fireEvent.click(screen.getByRole('combobox', { name: 'Mode' }))
    fireEvent.click(screen.getByRole('option', { name: 'Generation' }))
    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'lunar research approval' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    const keepEditing = await screen.findByRole('button', { name: 'Keep editing' })
    await act(async () => { fireEvent.click(keepEditing) })
    expect(workbench.optimize).not.toHaveBeenCalled()
    expect(screen.getByRole('heading', { name: 'Process Canvas' }).closest('.canvas-heading')).not.toHaveTextContent('accounts receivable process 0')
    expect(screen.getByLabelText('Business process requirement')).toHaveValue('lunar research approval')
  })

  it('opens element properties on right click, not ordinary selection', async () => {
    await search(createWorkbench())

    fireEvent.click(screen.getByRole('button', { name: 'Simulate left select' }))
    expect(screen.queryByRole('region', { name: 'Element properties' })).not.toBeInTheDocument()

    fireEvent.contextMenu(screen.getByRole('button', { name: 'Simulate right click' }))
    expect(screen.getByRole('region', { name: 'Element properties' })).toBeInTheDocument()
    expect(screen.getByLabelText('Element name')).toHaveValue('Review request')
  })

  it('automatically loads a recommended process without exposing an apply action or diagnostics', async () => {
    const workbench = createWorkbench()
    await search(workbench)
    expect(workbench.assist).toHaveBeenCalledWith(expect.objectContaining({ strategy: 'recommendation_first', topK: 1 }))
    expect(workbench.getProcessModel).toHaveBeenCalledWith(detail.process_id)
    expect(screen.queryByRole('button', { name: 'Use this process' })).not.toBeInTheDocument()
    expect(workbench.optimize).not.toHaveBeenCalled()
    expect(screen.queryByText(/Relevance ranking score/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/^Rank$/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/^#1$/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Relevance requires confirmation/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/threshold/i)).not.toBeInTheDocument()
    expect(screen.getByText('A reference process from your library is now on the canvas.')).toBeInTheDocument()
    expect(screen.getByText('Edit it to fit your needs, or switch to Generate to create a new process.')).toBeInTheDocument()
    const canvasHeading = screen.getByRole('heading', { name: 'Process Canvas' }).closest('.canvas-heading')
    const topbar = document.querySelector('.workbench-topbar')
    expect(canvasHeading).not.toHaveTextContent('accounts receivable process 0')
    expect(canvasHeading).toHaveTextContent('Converted · ready to edit')
    expect(canvasHeading).toContainElement(screen.getByRole('button', { name: 'Undo' }))
    expect(canvasHeading).toContainElement(screen.getByRole('button', { name: 'Redo' }))
    expect(canvasHeading).toContainElement(screen.getByRole('button', { name: 'Fit canvas' }))
    expect(canvasHeading).toContainElement(screen.getByRole('button', { name: 'Zoom out' }))
    expect(canvasHeading).toContainElement(screen.getByRole('button', { name: 'Zoom in' }))
    const canvasControls = screen.getByRole('toolbar', { name: 'Canvas actions' })
    const exportMenu = screen.getByText('Export').closest('details')
    const canvasWrap = screen.getByTestId('bpmn-canvas').closest('.canvas-wrap')
    expect(canvasControls.lastElementChild).toBe(exportMenu)
    expect(exportMenu?.querySelector('summary svg')).toBeInTheDocument()
    expect(canvasWrap).toContainElement(screen.getByText('Select an element to edit it. Press Escape to cancel placement.'))
    expect(document.querySelector('.canvas-footer')).not.toBeInTheDocument()
    expect(screen.queryByText('You can edit the current process directly in the canvas.')).not.toBeInTheDocument()
    expect(topbar).not.toContainElement(screen.getByRole('button', { name: 'Undo' }))
    expect(screen.getByRole('button', { name: 'Tools' })).toBeInTheDocument()
    expect(screen.getByRole('separator', { name: 'Resize canvas and assistant panels' })).toBeInTheDocument()
    expect(screen.getByRole('separator', { name: 'Resize modeling tools and canvas panels' })).toHaveAttribute('aria-valuenow', '88')
    fireEvent.click(screen.getByRole('button', { name: 'Collapse modeling tools' }))
    expect(screen.getByRole('separator', { name: 'Resize modeling tools and canvas panels' })).toHaveAttribute('aria-valuenow', '0')
    fireEvent.click(screen.getByRole('button', { name: 'Expand modeling tools' }))
    expect(screen.getByRole('separator', { name: 'Resize modeling tools and canvas panels' })).toHaveAttribute('aria-valuenow', '88')
    fireEvent.click(screen.getByRole('button', { name: 'Collapse process assistant' }))
    expect(screen.getByRole('separator', { name: 'Resize canvas and assistant panels' })).toHaveAttribute('aria-valuenow', '0')
    fireEvent.click(screen.getByRole('button', { name: 'Expand process assistant' }))
    expect(screen.getByRole('separator', { name: 'Resize canvas and assistant panels' })).toHaveAttribute('aria-valuenow', '300')
    expect(document.querySelector('.tool-rail')).toBeInTheDocument()
    expect(screen.queryByText('DERIVED EDITING REPRESENTATION')).not.toBeInTheDocument()
  })

  it('does not show conversion quality for a clean non-executable conversion', async () => {
    const workbench = createWorkbench()
    await search(workbench)

    expect(screen.queryByText(/Conversion quality/i)).not.toBeInTheDocument()
    expect(document.querySelector('.conversion-quality')).not.toBeInTheDocument()
  })

  it('shows conversion quality only for a true warning', async () => {
    const warningDetail = {
      ...detail,
      conversion: {
        ...detail.conversion,
        semantic_validation_status: 'passed_with_warnings' as const,
        diagnostics: [
          {
            code: 'unsupported_condition_context', severity: 'warning' as const,
            message: 'One condition cannot be represented.',
            source_element_ids: ['START_NODE'], derived_element_ids: ['Start_1'],
          },
        ],
      },
    }
    const workbench = createWorkbench({ getProcessModel: vi.fn().mockResolvedValue(warningDetail) })
    await search(workbench)

    expect(screen.getByText('Conversion quality · 1 warning')).toBeInTheDocument()
    expect(screen.getByText(/warning · unsupported condition context/i)).toBeInTheDocument()
    expect(document.querySelector('.conversion-quality.warning')).toBeInTheDocument()
  })

  it('preserves the current canvas when a later query has no match', async () => {
    const assist = vi.fn()
      .mockResolvedValueOnce(await createWorkbench().assist({ query: 'accounts receivable invoicing', intent: 'discover', strategy: 'recommendation_first', selectedElementIds: [], sessionMessages: [], topK: 1 }))
      .mockResolvedValueOnce({ query: 'plan approval for a lunar research expedition', status: 'no_effective_candidate', provider: 'deterministic_mock', strategy_used: 'recommendation_first', candidates: [], decision: { calibration_status: 'uncalibrated', fallback_reason: 'no_effective_candidate' } })
    const workbench = createWorkbench({ assist })
    await search(workbench)
    expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Process Canvas' }).closest('.canvas-heading')).not.toHaveTextContent('accounts receivable process 0')

    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'plan approval for a lunar research expedition' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    expect((await screen.findAllByText('No reference process was found. Switch to Generate to create one from your requirements.')).length).toBeGreaterThan(0)
    expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(screen.queryByText('accounts receivable process 0')).not.toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Switch to Generate' }).at(-1)!).toBeInTheDocument()
    fireEvent.click(screen.getByRole('combobox', { name: 'Mode' }))
    expect(screen.getByRole('option', { name: 'Generation' })).toBeEnabled()
  })

  it('runs a fresh recommendation for every shortcut click', async () => {
    const workbench = createWorkbench()
    render(<App workbench={workbench} />)

    fireEvent.click(screen.getByRole('button', { name: 'Accounts receivable invoicing' }))
    fireEvent.click(screen.getByRole('button', { name: 'Invoice and payment collection' }))
    fireEvent.click(screen.getByRole('button', { name: 'Lunar research approval' }))

    await waitFor(() => expect(workbench.assist).toHaveBeenCalledTimes(3))
    expect(workbench.assist).toHaveBeenNthCalledWith(1, expect.objectContaining({ query: 'accounts receivable invoicing', strategy: 'recommendation_first' }))
    expect(workbench.assist).toHaveBeenNthCalledWith(2, expect.objectContaining({ query: 'send invoices and collect customer payments', strategy: 'recommendation_first' }))
    expect(workbench.assist).toHaveBeenNthCalledWith(3, expect.objectContaining({ query: 'plan approval for a lunar research expedition', strategy: 'recommendation_first' }))
  })

  it('automatically opens a reference process and offers generation', async () => {
    const base = await createWorkbench().assist({ query: 'accounts receivable invoicing', intent: 'discover', strategy: 'recommendation_first', selectedElementIds: [], sessionMessages: [] })
    const workbench = createWorkbench({
      assist: vi.fn().mockResolvedValue({ ...base, status: 'low_match', candidates: [{ ...base.candidates[0], score: 0 }] }),
    })
    render(<App workbench={workbench} />)
    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'send invoices and collect customer payments' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))

    expect((await screen.findAllByText('A reference process from your library is now on the canvas.')).length).toBeGreaterThan(0)
    expect(screen.queryByRole('button', { name: 'Use this process' })).not.toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Switch to Generate' }).at(-1)!).toBeInTheDocument()
    expect(workbench.getProcessModel).toHaveBeenCalled()
    expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(screen.queryByText(/rank|score|threshold/i)).not.toBeInTheDocument()
  })

  it('generates from the requirement belonging to the clicked message, not the latest input', async () => {
    const workbench = createWorkbench({ optimize: vi.fn().mockResolvedValue(generatedResponse) })
    await search(workbench, 'first requirement')
    const input = screen.getByLabelText('Business process requirement')
    fireEvent.change(input, { target: { value: 'second requirement' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    await waitFor(() => expect(screen.getAllByRole('button', { name: 'Switch to Generate' })).toHaveLength(2))
    fireEvent.change(input, { target: { value: 'unsent text' } })
    fireEvent.click(screen.getAllByRole('button', { name: 'Switch to Generate' })[0])
    await screen.findByText('Generated process loaded')
    expect(workbench.optimize).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ query: 'first requirement', explicitUserAction: true }))
    expect(screen.getByRole('combobox', { name: 'Mode' })).toHaveTextContent('Generation')
  })

  it('preserves the edited canvas when importing a recommended BPMN fails', async () => {
    const workbench = createWorkbench()
    await search(workbench)
    fireEvent.click(screen.getByRole('button', { name: 'Simulate edit' }))
    vi.mocked(validateGeneratedBpmn).mockRejectedValueOnce(new Error('Invalid recommendation BPMN'))
    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'second requirement' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    fireEvent.click(await screen.findByRole('button', { name: 'Replace process' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The reference process could not be loaded. Your canvas is unchanged.')
    expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(document.querySelector('.draft-status.dirty')).not.toBeNull()
    expect(screen.getAllByText('A reference process from your library is now on the canvas.')).toHaveLength(1)
    expect(workbench.optimize).not.toHaveBeenCalled()
  })

  it('calls generation only after the explicit generate button is clicked', async () => {
    const workbench = createWorkbench({
      assist: vi.fn().mockResolvedValue(noResultResponse),
      optimize: vi.fn().mockResolvedValue(generatedResponse),
    })
    render(<App workbench={workbench} />)
    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'none' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    const generate = await latestGenerationButton()
    expect(workbench.optimize).not.toHaveBeenCalled()
    fireEvent.click(generate)
    await waitFor(() => expect(workbench.optimize).toHaveBeenCalledWith(expect.objectContaining({
      query: 'none', explicitUserAction: true,
    })))
    expect(await screen.findByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Mode' })).toHaveTextContent('Generation')
    expect(validateGeneratedBpmn).toHaveBeenCalledWith(EMPTY_BPMN_XML)
    expect(screen.getByText('Generated process loaded')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Process Canvas' }).closest('.canvas-heading')).not.toHaveTextContent('fixed bpmn fixture v1')
  })

  it('loads derived BPMN while retaining a ProcessGraph generation suggestion', async () => {
    const workbench = createWorkbench({
      assist: vi.fn().mockResolvedValue(noResultResponse),
      optimize: vi.fn().mockResolvedValue(adaptedGraphResponse),
    })
    render(<App workbench={workbench} />)
    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'none' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    fireEvent.click(await latestGenerationButton())

    expect(await screen.findByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(screen.getByText('Generated process loaded')).toBeInTheDocument()
  })

  it('preserves the current draft and messages when candidate BPMN import fails', async () => {
    const assist = vi.fn()
      .mockResolvedValueOnce(await createWorkbench().assist({ query: 'accounts receivable invoicing', intent: 'discover', strategy: 'recommendation_first', selectedElementIds: [], sessionMessages: [] }))
      .mockResolvedValueOnce(noResultResponse)
    const workbench = createWorkbench({ assist, optimize: vi.fn().mockResolvedValue(generatedResponse) })
    await search(workbench)
    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'none' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    vi.mocked(validateGeneratedBpmn).mockRejectedValueOnce(new Error('Candidate import failed'))
    const generate = await latestGenerationButton()
    fireEvent.click(generate)
    fireEvent.click(generate)

    expect(await screen.findByRole('alert')).toHaveTextContent('The generated process could not be opened')
    expect(workbench.optimize).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('accounts receivable process 0')).not.toBeInTheDocument()
    expect(screen.queryByText('Generated process loaded')).not.toBeInTheDocument()
  })

  it('keeps the current canvas when generation fails', async () => {
    const assist = vi.fn()
      .mockResolvedValueOnce(await createWorkbench().assist({ query: 'accounts receivable invoicing', intent: 'discover', strategy: 'recommendation_first', selectedElementIds: [], sessionMessages: [] }))
      .mockResolvedValueOnce(noResultResponse)
    const workbench = createWorkbench({
      assist,
      optimize: vi.fn().mockResolvedValue({ query: 'none', status: 'generation_failed', fallback_reason: 'mock failure' }),
    })
    await search(workbench)
    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'none' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    fireEvent.click(await latestGenerationButton())

    expect(await screen.findByRole('alert')).toHaveTextContent('The process could not be generated. Please try again.')
    expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Process Canvas' }).closest('.canvas-heading')).not.toHaveTextContent('accounts receivable process 0')
  })

  it('does not request generation when dirty-canvas replacement is cancelled', async () => {
    const assist = vi.fn()
      .mockResolvedValueOnce(await createWorkbench().assist({ query: 'accounts receivable invoicing', intent: 'discover', strategy: 'recommendation_first', selectedElementIds: [], sessionMessages: [] }))
      .mockResolvedValueOnce(noResultResponse)
    const workbench = createWorkbench({ assist, optimize: vi.fn().mockResolvedValue(generatedResponse) })
    await search(workbench)
    fireEvent.click(screen.getByRole('button', { name: 'Simulate edit' }))
    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'none' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    fireEvent.click(await latestGenerationButton())
    const keepEditing = await screen.findByRole('button', { name: 'Keep editing' })
    await act(async () => { fireEvent.click(keepEditing) })

    expect(workbench.optimize).not.toHaveBeenCalled()
    expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Process Canvas' }).closest('.canvas-heading')).not.toHaveTextContent('accounts receivable process 0')
  })

  it('confirms dirty replacement and sends only one generation request', async () => {
    const assist = vi.fn()
      .mockResolvedValueOnce(await createWorkbench().assist({ query: 'accounts receivable invoicing', intent: 'discover', strategy: 'recommendation_first', selectedElementIds: [], sessionMessages: [] }))
      .mockResolvedValueOnce(noResultResponse)
    let resolveGeneration: (value: typeof generatedResponse) => void = () => undefined
    const optimize = vi.fn().mockReturnValue(new Promise((resolve) => { resolveGeneration = resolve }))
    const workbench = createWorkbench({ assist, optimize })
    await search(workbench)
    fireEvent.click(screen.getByRole('button', { name: 'Simulate edit' }))
    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'none' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    const generate = await latestGenerationButton()
    fireEvent.click(generate)
    fireEvent.click(generate)
    fireEvent.click(await screen.findByRole('button', { name: 'Replace process' }))
    await waitFor(() => expect(optimize).toHaveBeenCalledTimes(1))
    expect(optimize).toHaveBeenCalledTimes(1)
    resolveGeneration(generatedResponse)

    expect(await screen.findByText('Generated process loaded')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Process Canvas' }).closest('.canvas-heading')).not.toHaveTextContent('fixed bpmn fixture v1')
  })

  it('keeps the current process when automatic recommended replacement is cancelled', async () => {
    const workbench = createWorkbench()
    await search(workbench)
    fireEvent.click(screen.getByRole('button', { name: 'Simulate edit' }))
    const input = screen.getByLabelText('Business process requirement')
    fireEvent.change(input, { target: { value: 'purchase order approval' } })
    fireEvent.click(screen.getByRole('button', { name: /^Send/ }))
    await waitFor(() => expect(workbench.assist).toHaveBeenCalledTimes(2))
    const keepEditing = await screen.findByRole('button', { name: 'Keep editing' })
    await act(async () => { fireEvent.click(keepEditing) })
    expect(workbench.getProcessModel).toHaveBeenCalledTimes(1)
    expect(workbench.optimize).not.toHaveBeenCalled()
    expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Process Canvas' }).closest('.canvas-heading')).not.toHaveTextContent('accounts receivable process 0')
    expect(screen.queryByRole('button', { name: 'Use this process' })).not.toBeInTheDocument()
  })

  it('imports one DOT/GV file through the shared conversion endpoint', async () => {
    const workbench = createWorkbench()
    render(<App workbench={workbench} />)
    const file = new File(['digraph { START_NODE -> END_NODE }'], 'custom.gv', { type: 'text/vnd.graphviz' })
    fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, { target: { files: [file] } })
    expect(await screen.findByText('The imported DOT process has been converted and opened in the canvas.')).toBeInTheDocument()
    expect(workbench.convertDot).toHaveBeenCalledWith('custom.gv', expect.stringContaining('digraph'))
    expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
  })

  it('imports BPMN directly without sending XML to the DOT converter', async () => {
    const workbench = createWorkbench()
    render(<App workbench={workbench} />)
    const picker = document.querySelector('input[type="file"]') as HTMLInputElement
    expect(picker.accept).toContain('.bpmn')
    fireEvent.change(picker, { target: { files: [new File([EMPTY_BPMN_XML], 'custom.bpmn')] } })
    expect(await screen.findByText('The imported BPMN process has been opened in the canvas.')).toBeInTheDocument()
    expect(validateGeneratedBpmn).toHaveBeenCalledWith(EMPTY_BPMN_XML)
    expect(workbench.convertDot).not.toHaveBeenCalled()
    expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(screen.queryByText('custom')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Download original BPMN' })).toBeInTheDocument()
  })

  it('preserves the existing process when an imported BPMN file fails validation', async () => {
    const workbench = createWorkbench()
    await search(workbench)
    vi.mocked(validateGeneratedBpmn).mockRejectedValueOnce(new Error('Invalid BPMN file'))
    fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, {
      target: { files: [new File(['<broken>'], 'broken.bpmn')] },
    })
    expect(await screen.findByText('Invalid BPMN file')).toBeInTheDocument()
    expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Process Canvas' }).closest('.canvas-heading')).not.toHaveTextContent('accounts receivable process 0')
    expect(workbench.convertDot).not.toHaveBeenCalled()
  })

  it('imports response JSON with only an assistant acknowledgement and no generation request', async () => {
    vi.stubGlobal('crypto', testCrypto)
    const workbench = createWorkbench()
    render(<App workbench={workbench} />)
    const response = { ...adaptedGraphResponse, query: 'Inspect a shipment.', usage: { prompt_tokens: 3318, completion_tokens: 89, total_tokens: 3407, latency_ms: 5405 } }
    fireEvent.change(document.querySelector('input[type=file]')!, { target: { files: [new File([JSON.stringify(response)], 'response.json')] } })
    expect(await screen.findByText('Generated process loaded')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Imported generation record' })).not.toBeInTheDocument()
    expect(document.querySelector('.imported-generation')).toBeNull()
    expect(screen.queryByText('Inspect a shipment.')).not.toBeInTheDocument()
    expect(screen.queryByText('Server-reported validation')).not.toBeInTheDocument()
    expect(screen.queryByText(/3318 \/ 89 \/ 3407/)).not.toBeInTheDocument()
    expect(workbench.optimize).not.toHaveBeenCalled()
    expect(workbench.assist).not.toHaveBeenCalled()
    expect(workbench.convertDot).not.toHaveBeenCalled()
    expect(workbench.publish).not.toHaveBeenCalled()
  })

  it('does not call a model from the portable offline workspace', async () => {
    vi.stubEnv('VITE_OFFLINE_GENERATION_IMPORT', 'true')
    try {
      const workbench = createWorkbench()
      render(<App workbench={workbench} />)
      fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'Generate something' } })
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      expect(await screen.findByText(/No model request was sent/)).toBeInTheDocument()
      expect(workbench.optimize).not.toHaveBeenCalled()
      expect(workbench.assist).not.toHaveBeenCalled()
    } finally { vi.unstubAllEnvs() }
  })

  it('delivers a technically valid reference even when semantic review reports a deviation', async () => {
    vi.stubGlobal('crypto', testCrypto)
    const workbench = createWorkbench()
    render(<App workbench={workbench} />)
    const response = { ...adaptedGraphResponse, narrative: 'This model says everything is fully correct.',
      suggestion: { ...adaptedGraphResponse.suggestion, graph: { ...adaptedGraphResponse.suggestion.graph,
        metadata: { provenance: { semantic_review: 'failed', known_issue: 'AND instead of OR', requires_semantic_review: true } },
      } } }
    fireEvent.change(document.querySelector('input[type=file]')!, { target: { files: [new File([JSON.stringify(response)], 'response.json')] } })
    expect(await screen.findByText('Generated process loaded')).toBeInTheDocument()
    expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(validateGeneratedBpmn).toHaveBeenCalledWith(EMPTY_BPMN_XML)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText('This model says everything is fully correct.')).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Imported generation record' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Simulate edit' }))
    expect(document.querySelector('.draft-status.dirty')).not.toBeNull()
    expect(workbench.optimize).not.toHaveBeenCalled()
  })

  it('shows an existing clarification marker without withholding an editable result', async () => {
    vi.stubGlobal('crypto', testCrypto)
    const workbench = createWorkbench()
    render(<App workbench={workbench} />)
    const response = { ...adaptedGraphResponse,
      suggestion: { ...adaptedGraphResponse.suggestion, graph: { ...adaptedGraphResponse.suggestion.graph,
        metadata: { provenance: { requires_clarification: true } },
      } } }
    fireEvent.change(document.querySelector('input[type=file]')!, { target: { files: [new File([JSON.stringify(response)], 'response.json')] } })
    expect(await screen.findByText('Generated process loaded')).toBeInTheDocument()
    expect(screen.getByText('Some relationships need clarification. Review the marked steps in the canvas.')).toBeInTheDocument()
    expect(screen.getByTestId('bpmn-canvas')).toBeInTheDocument()
    expect(workbench.optimize).not.toHaveBeenCalled()
  })

  it('shows failed JSON without replacing the edited canvas or conversation', async () => {
    vi.stubGlobal('crypto', testCrypto)
    const workbench = createWorkbench()
    await search(workbench)
    fireEvent.click(screen.getByRole('button', { name: 'Simulate edit' }))
    const canvas = screen.getByTestId('bpmn-canvas')
    const feed = document.querySelector('.assistant-feed')!.innerHTML
    const response = { query: 'Inspect a parcel.', model: 'v3-checkpoint-120', status: 'generation_failed', error_code: 'invalid_plan_expansion', validation_status: 'not_run', suggestion: null }
    fireEvent.change(document.querySelector('input[type=file]')!, { target: { files: [new File([JSON.stringify(response)], 'response.json')] } })
    expect(await screen.findByRole('alert')).toHaveTextContent('did not pass validation')
    expect(screen.getByTestId('bpmn-canvas')).toBe(canvas)
    expect(document.querySelector('.draft-status.dirty')).not.toBeNull()
    expect(document.querySelector('.assistant-feed')!.innerHTML).toBe(feed)
    expect(screen.queryByRole('region', { name: 'Imported generation record' })).not.toBeInTheDocument()
    expect(screen.queryByText('Generated process loaded')).not.toBeInTheDocument()
    expect(workbench.optimize).not.toHaveBeenCalled()
  })

  it.each(['{broken', JSON.stringify({ status: 'plan', flow: {} })])('rejects malformed or wrong JSON without losing edits: %s', async text => {
    const workbench = createWorkbench()
    await search(workbench)
    fireEvent.click(screen.getByRole('button', { name: 'Simulate edit' }))
    const canvas = screen.getByTestId('bpmn-canvas')
    fireEvent.change(document.querySelector('input[type=file]')!, { target: { files: [new File([text], 'response.json')] } })
    await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument())
    expect(screen.getByTestId('bpmn-canvas')).toBe(canvas)
    expect(document.querySelector('.draft-status.dirty')).not.toBeNull()
    expect(workbench.optimize).not.toHaveBeenCalled()
  })

  it('cancels dirty JSON replacement without changing the canvas', async () => {
    vi.stubGlobal('crypto', testCrypto)
    const workbench = createWorkbench()
    await search(workbench)
    fireEvent.click(screen.getByRole('button', { name: 'Simulate edit' }))
    const canvas = screen.getByTestId('bpmn-canvas')
    fireEvent.change(document.querySelector('input[type=file]')!, { target: { files: [new File([JSON.stringify(adaptedGraphResponse)], 'response.json')] } })
    const keepEditing = await screen.findByRole('button', { name: 'Keep editing' })
    await act(async () => { fireEvent.click(keepEditing) })
    expect(screen.getByTestId('bpmn-canvas')).toBe(canvas)
    expect(screen.queryByRole('region', { name: 'Imported generation record' })).not.toBeInTheDocument()
    expect(document.querySelector('.draft-status.dirty')).not.toBeNull()
  })

  it('keeps edits when BPMN inside a valid JSON response fails pre-import', async () => {
    vi.stubGlobal('crypto', testCrypto)
    const workbench = createWorkbench()
    await search(workbench)
    fireEvent.click(screen.getByRole('button', { name: 'Simulate edit' }))
    const canvas = screen.getByTestId('bpmn-canvas')
    vi.mocked(validateGeneratedBpmn).mockRejectedValueOnce(new Error('Invalid candidate BPMN'))
    fireEvent.change(document.querySelector('input[type=file]')!, { target: { files: [new File([JSON.stringify(adaptedGraphResponse)], 'response.json')] } })
    fireEvent.click(await screen.findByRole('button', { name: 'Replace process' }))
    expect(await screen.findByText('Invalid candidate BPMN')).toBeInTheDocument()
    expect(screen.getByTestId('bpmn-canvas')).toBe(canvas)
    expect(document.querySelector('.draft-status.dirty')).not.toBeNull()
    expect(workbench.optimize).not.toHaveBeenCalled()
  })

  it('offers SVG, PNG, BPMN, and exact original GV downloads', async () => {
    const workbench = createWorkbench()
    const createObjectURL = vi.fn().mockReturnValue('blob:test')
    const revokeObjectURL = vi.fn()
    vi.stubGlobal('URL', { createObjectURL, revokeObjectURL })
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)
    class MockImage {
      naturalWidth = 100
      naturalHeight = 60
      onload: null | (() => void) = null
      onerror: null | (() => void) = null
      set src(_value: string) { queueMicrotask(() => this.onload?.()) }
    }
    vi.stubGlobal('Image', MockImage)
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ fillStyle: '', fillRect: vi.fn(), drawImage: vi.fn() } as unknown as CanvasRenderingContext2D)
    vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((callback) => callback(new Blob(['png'], { type: 'image/png' })))
    await search(workbench)
    fireEvent.click(screen.getByRole('button', { name: 'Download SVG' }))
    fireEvent.click(screen.getByRole('button', { name: 'Download PNG' }))
    fireEvent.click(screen.getByRole('button', { name: 'Download BPMN' }))
    fireEvent.click(screen.getByRole('button', { name: 'Download original GV' }))
    await waitFor(() => expect(createObjectURL).toHaveBeenCalled())
    await waitFor(() => expect(click).toHaveBeenCalledTimes(4))
    expect(workbench.publish).not.toHaveBeenCalled()
    vi.useFakeTimers()
    try {
      await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Download BPMN' })) })
      expect(screen.getByText('The latest editable BPMN file was downloaded.')).toBeVisible()
      act(() => { vi.advanceTimersByTime(4000) })
      expect(screen.queryByText('The latest editable BPMN file was downloaded.')).not.toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('Process Library navigation preparation', () => {
  afterEach(() => {
    window.history.replaceState(null, '', window.location.pathname + window.location.search)
  })

  it('opens a library version in the existing editable workspace without publishing changes', async () => {
    vi.spyOn(libraryClient, 'hasToken').mockReturnValue(true)
    vi.spyOn(libraryClient, 'capabilities').mockResolvedValue({ library_id: 'default', library_title: 'Default', mode: 'controlled_shared_token', max_zip_bytes: 1000, max_files: 10, max_file_bytes: 1000, terminal_stage: 'ready', indexing_enabled: true })
    vi.spyOn(libraryClient, 'listJobs').mockResolvedValue({ jobs: [], total: 0, page: 1, page_size: 20 })
    vi.spyOn(libraryClient, 'listProcesses').mockResolvedValue({ items: [{ process_id: 'process_library', version_id: 'version_original', title: 'Library approval', format: 'bpmn_xml', created_at: '2026-10-31T00:00:00Z', processing_status: 'ready', index_status: 'ready', indexed: true, error_code: null, can_retry: false }], total: 1, page: 1, page_size: 20, counts: { total: 1, ready: 1, pending: 0 } })
    const get = vi.spyOn(libraryClient, 'getProcess').mockResolvedValue({ ...detail, process_id: 'process_library', version_id: 'version_original', notation: 'bpmn' })
    const workbench = createWorkbench()
    render(<App workbench={workbench} />)
    fireEvent.click(screen.getByRole('button', { name: 'Process Library' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Open' }))
    await waitFor(() => expect(window.location.hash).toBe('#/workspace'))
    expect(get).toHaveBeenCalledWith('process_library', 'version_original')
    expect(screen.getByTestId('bpmn-canvas')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Simulate edit' }))
    expect(document.querySelector('.draft-status.dirty')).not.toBeNull()
    expect(screen.getByRole('button', { name: 'Download BPMN' })).toBeInTheDocument()
    expect(workbench.publish).not.toHaveBeenCalled()
    expect(workbench.assist).not.toHaveBeenCalled()
    expect(workbench.optimize).not.toHaveBeenCalled()
  })

  it('defaults to personal browsing with no credential form', async () => {
    vi.spyOn(libraryClient, 'listProcesses').mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20, counts: { total: 0, ready: 0, pending: 0 } })
    const workbench = createWorkbench()
    render(<App workbench={workbench} />)
    fireEvent.click(screen.getByRole('button', { name: 'Process Library' }))
    expect(await screen.findByRole('heading', { name: 'Process Library' })).toBeVisible()
    expect(screen.getByRole('tab', { name: 'My processes' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('searchbox')).toBeEnabled()
    expect(screen.queryByLabelText('Development access token')).not.toBeInTheDocument()
    expect(workbench.publish).not.toHaveBeenCalled()
    expect(workbench.assist).not.toHaveBeenCalled()
  })

  it('navigates library sections and categories independently with the keyboard', async () => {
    vi.spyOn(libraryClient, 'listProcesses').mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20, counts: { total: 0, ready: 0, pending: 0 } })
    window.history.replaceState(null, '', '#/library')
    render(<App workbench={createWorkbench()} />)
    const processes = screen.getByRole('tab', { name: 'Processes' })
    fireEvent.keyDown(processes, { key: 'End' })
    const imports = screen.getByRole('tab', { name: 'Import tasks' })
    expect(imports).toHaveFocus()
    expect(imports).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    fireEvent.keyDown(imports, { key: 'Home' })
    expect(processes).toHaveFocus()
    const restoredMine = screen.getByRole('tab', { name: 'My processes' })
    fireEvent.keyDown(restoredMine, { key:'End' })
    expect(screen.getByRole('tab', { name:'Public examples' })).toHaveFocus()
    expect(processes).toHaveAttribute('aria-selected','true')
    fireEvent.keyDown(screen.getByRole('tab', { name:'Public examples' }), { key:'Home' })
    expect(screen.getByRole('tab', { name:'My processes' })).toHaveFocus()
    expect(screen.getByRole('table')).toBeVisible()
    await screen.findByText('No processes yet.')
  })

  it('retains the mounted modeler, edits, selection, messages and input on return', async () => {
    const workbench = createWorkbench()
    await search(workbench)
    const canvas = screen.getByTestId('bpmn-canvas')
    fireEvent.click(screen.getByRole('button', { name: 'Simulate edit' }))
    fireEvent.click(screen.getByRole('button', { name: 'Simulate left select' }))
    fireEvent.change(screen.getByLabelText('Business process requirement'), { target: { value: 'Unsent requirement' } })
    const calls = vi.mocked(workbench.assist).mock.calls.length
    fireEvent.click(screen.getByRole('button', { name: 'Process Library' }))
    await screen.findByRole('heading', { name: 'Process Library' })
    expect(canvas).toBeInTheDocument()
    expect(canvas).not.toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Back' }))
    await screen.findByRole('button', { name: 'Import' })
    expect(screen.getByTestId('bpmn-canvas')).toBe(canvas)
    expect(canvas).toBeVisible()
    expect(screen.getByLabelText('Business process requirement')).toHaveValue('Unsent requirement')
    expect(screen.getByText('Edited · not saved')).toBeVisible()
    expect(screen.getByText('1 element(s) selected.')).toBeVisible()
    expect(workbench.assist).toHaveBeenCalledTimes(calls)
    expect(workbench.publish).not.toHaveBeenCalled()
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('reacts to browser history navigation without recreating the workspace', async () => {
    render(<App workbench={createWorkbench()} />)
    const composer = screen.getByLabelText('Business process requirement')
    window.history.replaceState(null, '', '#/library')
    fireEvent(window, new HashChangeEvent('hashchange'))
    await screen.findByRole('heading', { name: 'Process Library' })
    window.history.replaceState(null, '', '#/workspace')
    fireEvent(window, new HashChangeEvent('hashchange'))
    await screen.findByRole('heading', { name: 'Find a process to begin' })
    expect(screen.getByLabelText('Business process requirement')).toBe(composer)
  })
})
