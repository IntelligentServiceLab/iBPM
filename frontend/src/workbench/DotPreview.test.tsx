import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import DotPreview from './DotPreview'
import { renderDot } from './dotRenderer'

vi.mock('./dotRenderer', () => ({ renderDot: vi.fn() }))

const artifact = {
  process_id: 'purchase.gv', notation: 'workflow_graph' as const, notation_confidence: 1,
  source_representation: { format: 'dot' as const, content: 'digraph process {}' },
  preview_representation: { format: 'dot' as const, content: 'digraph process {}' },
  capabilities: { preview: true, edit: false, export: ['dot' as const] },
  checksum_sha256: 'abc123', source_immutable: true as const,
}

describe('DOT fallback preview', () => {
  beforeEach(() => vi.mocked(renderDot).mockReset())

  it('shows English source metadata and the rendered graph', async () => {
    vi.mocked(renderDot).mockResolvedValue('<svg aria-label="Process preview"><text>Purchase approval</text></svg>')
    render(<DotPreview artifact={artifact} onClose={vi.fn()} />)
    expect(screen.getByText('Workflow graph')).toBeInTheDocument()
    expect(screen.getByText('DOT/GV source')).toBeInTheDocument()
    expect(await screen.findByText('Purchase approval')).toBeInTheDocument()
  })

  it('keeps original GV download available after a render error and supports retry', async () => {
    vi.mocked(renderDot).mockRejectedValueOnce(new Error('Render timeout')).mockResolvedValueOnce('<svg><text>Recovered</text></svg>')
    render(<DotPreview artifact={artifact} onClose={vi.fn()} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Render timeout')
    expect(screen.getAllByRole('button', { name: 'Download original GV' }).length).toBeGreaterThan(0)
    fireEvent.click(screen.getByRole('button', { name: 'Retry preview' }))
    await waitFor(() => expect(renderDot).toHaveBeenCalledTimes(2))
    expect(await screen.findByText('Recovered')).toBeInTheDocument()
  })
})
