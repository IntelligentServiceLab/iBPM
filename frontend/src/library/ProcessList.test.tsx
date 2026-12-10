import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ProcessList from './ProcessList'
import { libraryClient } from './client'
import { EMPTY_BPMN_XML } from '../workbench/defaultXml'

const item = { process_id: 'process_a', version_id: 'version_a', title: 'Approval', format: 'bpmn_xml' as const,
  created_at: '2026-10-31T00:00:00Z', processing_status: 'failed', index_status: 'pending', indexed: false,
  error_code: 'description_failed', can_retry: true }
afterEach(() => vi.restoreAllMocks())

describe('Process Library browsing', () => {
  it('confirms deletion in a styled dialog and reloads the real list after success', async () => {
    const response = { items: [item], total: 1, page: 1, page_size: 20, counts: { total: 1, ready: 0, pending: 1 } }
    vi.spyOn(libraryClient, 'listProcesses').mockResolvedValueOnce(response)
      .mockResolvedValue({ ...response, items: [], total: 0 })
    const remove = vi.spyOn(libraryClient, 'deleteProcess').mockResolvedValue({ status: 'deleted' })
    render(<ProcessList query="" status="" revision={0} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Delete process?' })
    expect(within(dialog).getByText('Approval')).toBeVisible()
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toHaveFocus()
    expect(remove).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    expect(await screen.findByText('No processes yet.')).toBeVisible()
    expect(remove).toHaveBeenCalledWith(item.process_id, item.version_id)
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('cancels deletion without a request and retains the process when deletion fails', async () => {
    vi.spyOn(libraryClient, 'listProcesses').mockResolvedValue({ items: [item], total: 1, page: 1, page_size: 20,
      counts: { total: 1, ready: 0, pending: 1 } })
    const remove = vi.spyOn(libraryClient, 'deleteProcess').mockRejectedValue(new Error('Deletion unavailable'))
    render(<ProcessList query="" status="" revision={0} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    fireEvent.keyDown(screen.getByRole('alertdialog'), { key: 'Escape' })
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(remove).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Deletion unavailable')
    expect(screen.getByText('Approval', { selector: 'td' })).toBeVisible()
  })
  it('uses only filter categories as row statuses', async () => {
    const items = ['awaiting_description', 'indexing', 'ready', 'unsupported', 'cached'].map((state, i) => ({
      ...item, process_id: `process_${i}`, title: `Process ${i}`, processing_status: state,
      indexed: state === 'cached', can_retry: false,
    }))
    vi.spyOn(libraryClient, 'listProcesses').mockResolvedValue({ items, total: 5, page: 1, page_size: 20,
      counts: { total: 5, ready: 1, pending: 4 } })
    render(<ProcessList query="" status="" revision={0} />)
    await screen.findByText('Process 0')
    expect(screen.getAllByText('Pending', { selector: '.library-state' })).toHaveLength(3)
    expect(screen.getByText('Issues', { selector: '.library-state' })).toBeVisible()
    expect(screen.getByText('Ready', { selector: '.library-state' })).toBeVisible()
    for (const stage of ['Awaiting description', 'Indexing', 'Awaiting index', 'Unsupported']) {
      expect(screen.queryByText(stage)).not.toBeInTheDocument()
    }
    expect(screen.queryByText('Completed')).not.toBeInTheDocument()
  })
  it('uses the matching total across pages and hides stale results while a query loads', async () => {
    const response = {items:[item],total:21,page:1,page_size:20,counts:{total:100,ready:80,pending:20}}
    let finish!: (value:typeof response) => void
    const list = vi.spyOn(libraryClient,'listProcesses').mockResolvedValue(response)
    const view = render(<ProcessList query="" status="" revision={0} />)
    expect(screen.getByText('Loading processes…')).toBeVisible()
    expect(await screen.findByText('21 processes')).toBeVisible()
    fireEvent.click(screen.getByRole('button',{name:'Next'}))
    expect(screen.queryByText('21 processes')).not.toBeInTheDocument()
    await waitFor(() => expect(list).toHaveBeenLastCalledWith('','',2))
    expect(await screen.findByText('21 processes')).toBeVisible()
    list.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    view.rerender(<ProcessList key="new-query" query="new" status="ready" revision={0} />)
    expect(screen.getByText('Loading processes…')).toBeVisible()
    expect(screen.queryByText('21 processes')).not.toBeInTheDocument()
    expect(screen.queryByText('Approval')).not.toBeInTheDocument()
    await waitFor(() => expect(list).toHaveBeenLastCalledWith('new','ready',1))
    await act(async () => finish({...response,total:1}))
    expect(screen.getByText('1 process')).toBeVisible()
  })

  it('reports failure without a fabricated zero and recovers to a real empty result', async () => {
    const list = vi.spyOn(libraryClient,'listProcesses').mockRejectedValue(new Error('Offline'))
    const view = render(<ProcessList query="" status="" revision={0} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Refresh to try again')
    expect(screen.getByText('Process count unavailable.')).toBeVisible()
    expect(screen.queryByText('0 processes')).not.toBeInTheDocument()
    expect(screen.queryByText('No processes yet.')).not.toBeInTheDocument()
    list.mockResolvedValue({items:[],total:0,page:1,page_size:20,counts:{total:10,ready:10,pending:0}})
    view.rerender(<ProcessList query="" status="" revision={1} />)
    expect(screen.getByText('Loading processes…')).toBeVisible()
    expect(await screen.findByText('0 processes')).toBeVisible()
    expect(screen.getByText('No processes yet.')).toBeVisible()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
  it('browses the read-only baseline without an upload connection or fabricated versions', async () => {
    vi.spyOn(libraryClient, 'listBaselineProcesses').mockResolvedValue({ items: [{ ...item, process_id: 'approval.gv',
      version_id: null, created_at: null, source_kind: 'baseline', asset_id: 'a'.repeat(64), processing_status: 'cached',
      indexed: true, can_retry: false, error_code: null }], total: 1, page: 1, page_size: 20, counts: { total: 1, ready: 1, pending: 0 } })
    const detail = { editor_representation: { format: 'bpmn_xml', content: EMPTY_BPMN_XML } } as never
    const get = vi.spyOn(libraryClient, 'getBaselineProcess').mockResolvedValue(detail)
    const open = vi.fn()
    render(<ProcessList source="baseline" query="" status="" revision={0} onOpen={open} />)
    expect(await screen.findByText('Approval')).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Version' })).not.toBeInTheDocument()
    expect(screen.queryByText('Details')).not.toBeInTheDocument()
    expect(screen.getByText('Ready', { selector: '.library-state' })).toBeInTheDocument()
    expect(screen.queryByText('Retry')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Open' }))
    await waitFor(() => expect(open).toHaveBeenCalledWith(detail))
    expect(get).toHaveBeenCalledWith('approval.gv', 'a'.repeat(64))
  })
  it('queries, filters, retries and opens exact versions with the existing BPMN representation', async () => {
    const list = vi.spyOn(libraryClient, 'listProcesses').mockResolvedValue({ items: [item], total: 1,
      page: 1, page_size: 20, counts: { total: 1, ready: 0, pending: 1 } })
    const detail = { process_id: item.process_id, version_id: item.version_id, notation: 'bpmn' as const,
      notation_confidence: 1, source_representation: { format: 'bpmn_xml' as const, content: EMPTY_BPMN_XML },
      editor_representation: { format: 'bpmn_xml' as const, content: EMPTY_BPMN_XML },
      capabilities: { preview: true, edit: true, export: ['bpmn_xml' as const] }, checksum_sha256: 'test', source_immutable: true as const }
    const get = vi.spyOn(libraryClient, 'getProcess').mockResolvedValue(detail)
    const retry = vi.spyOn(libraryClient, 'retryProcess').mockResolvedValue({ status: 'retry_pending' })
    const open = vi.fn()
    const view = render(<ProcessList onOpen={open} query="" status="" revision={0} />)
    await screen.findByText('Approval')
    expect(screen.getByText('BPMN')).toBeInTheDocument()
    expect(screen.getByText('Issues')).toBeInTheDocument()
    expect(screen.getByText('1 process')).toBeVisible()
    view.rerender(<ProcessList onOpen={open} query="approval" status="issues" revision={0} />)
    await waitFor(() => expect(list).toHaveBeenLastCalledWith('approval', 'issues', 1))
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(retry).toHaveBeenCalledWith(item.process_id, item.version_id))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Open' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Open' }))
    await waitFor(() => expect(open).toHaveBeenCalledWith(detail))
    expect(get).toHaveBeenCalledWith(item.process_id, item.version_id)
  })

  it('reports an editor import failure without invoking a publication request', async () => {
    vi.spyOn(libraryClient, 'listProcesses').mockResolvedValue({ items: [item], total: 1, page: 1, page_size: 20, counts: { total: 1, ready: 0, pending: 1 } })
    vi.spyOn(libraryClient, 'getProcess').mockResolvedValue({ editor_representation: { format: 'bpmn_xml', content: 'invalid' } } as never)
    render(<ProcessList onOpen={vi.fn().mockRejectedValue(new Error('import failed'))} query="" status="" revision={0} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Open' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Your workspace has been kept.')
  })
})
