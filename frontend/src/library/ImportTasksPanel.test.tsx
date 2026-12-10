import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ImportTasksPanel from './ImportTasksPanel'
import type { LibraryClient } from './client'
import type { ImportCapabilities, ImportItem, ImportJob, ImportReceipt } from './types'

const capabilities: ImportCapabilities = { library_id: 'default', library_title: 'Default library', mode: 'controlled_shared_token', max_zip_bytes: 1024 * 1024, max_files: 2000, max_file_bytes: 2_000_000, terminal_stage: 'awaiting_description', indexing_enabled: false }
const job: ImportJob = { import_job_id: 'job_test', library_id: 'default', source_namespace: 'test-source', archive_name: 'processes.zip', created_at: 1700000000, updated_at: 1700000000, status: 'received', total_files: 2, completed: 0, pending: 2, saved: 2, converted: 0, awaiting_description: 0, unsupported: 0, failed: 0, skipped: 0, indexed: 0, polling_required: true, error_code: null, error_message: null }
const item: ImportItem = { item_id: 'item_one', relative_path: 'first.gv', file_format: 'gv', byte_size: 25, checksum: 'hash', status: 'failed', process_id: null, version_id: null, error_code: 'processing_error', error_message: 'A limited retry is available.', warnings: [], attempts: 1, max_attempts: 3, can_retry: true, indexed: false }

function client(overrides: Partial<LibraryClient> = {}): LibraryClient {
  return {
    baselineCapabilities: vi.fn(), listBaselineProcesses: vi.fn(), getBaselineProcess: vi.fn(),
    listProcesses: vi.fn(), getProcess: vi.fn(), retryProcess: vi.fn(), deleteProcess: vi.fn(),
    hasToken: vi.fn().mockReturnValue(false), disconnect: vi.fn(),
    connect: vi.fn().mockResolvedValue(capabilities), capabilities: vi.fn().mockResolvedValue(capabilities),
    listJobs: vi.fn().mockResolvedValue({ jobs: [], total: 0, page: 1, page_size: 20 }),
    getJob: vi.fn().mockResolvedValue(job),
    getItems: vi.fn().mockResolvedValue({ items: [], total: 0, page: 1, page_size: 20 }),
    retryItem: vi.fn().mockResolvedValue({ status: 'retry_pending' }),
    upload: vi.fn().mockResolvedValue({ import_job_id: 'job_test', status: 'received', total_files: 2 }),
    ...overrides,
  }
}

async function connect(api: LibraryClient) {
  render(<ImportTasksPanel client={api} />)
  await screen.findByRole('heading', { name: 'Import processes' })
}

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

describe('P2 import tasks', () => {
  it('reports actual partial counts and allows acknowledgement without retrying', async () => {
    const api = client({ listJobs:vi.fn().mockResolvedValue({jobs:[{...job,total_files:20,completed:20,pending:0,failed:2,status:'completed_with_issues',polling_required:false}],total:1,page:1,page_size:20}) })
    await connect(api)
    expect(await screen.findByText('Conversion finished')).toBeVisible()
    expect(screen.getByText('18 converted · 2 need attention.')).toBeVisible()
    expect(screen.getByRole('button', {name:'View task job_test'})).toHaveTextContent('View issues')
    fireEvent.click(screen.getByRole('checkbox', {name:'Acknowledge conversion of processes.zip'}))
    expect(screen.queryByText('processes.zip')).not.toBeInTheDocument()
    expect(api.retryItem).not.toHaveBeenCalled()
  })
  it('keeps unfinished batches processing even if a file has already failed', async () => {
    const api = client({ listJobs:vi.fn().mockResolvedValue({jobs:[{...job,completed:1,pending:1,failed:1}],total:1,page:1,page_size:20}) })
    await connect(api)
    expect(await screen.findByText('Converting your files…')).toBeVisible()
    expect(screen.getByText('This may take a little while.')).toBeVisible()
    expect(screen.getByRole('img', {name:'Conversion in progress'})).toBeVisible()
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
  })
  it('shows a concise conversion result and hides it when acknowledged', async () => {
    const api = client({ listJobs:vi.fn().mockResolvedValue({jobs:[{...job,status:'awaiting_description',completed:2,pending:0,polling_required:false}],total:1,page:1,page_size:20}) })
    await connect(api)
    const acknowledge = await screen.findByRole('checkbox', {name:'Acknowledge conversion of processes.zip'})
    expect(screen.getByText('Conversion complete')).toBeVisible()
    expect(screen.getByText('2 files converted successfully.')).toBeVisible()
    expect(screen.queryByText('Awaiting description')).not.toBeInTheDocument()
    fireEvent.click(acknowledge)
    expect(screen.queryByText('processes.zip')).not.toBeInTheDocument()
    expect(screen.getByText('No pending imports.')).toBeVisible()
    expect(api.retryItem).not.toHaveBeenCalled()
  })
  it('uses the login session automatically and never shows a token form', async () => {
    const api = client()
    const store = vi.spyOn(Storage.prototype, 'setItem')
    await connect(api)
    expect(screen.queryByLabelText('Development access token')).not.toBeInTheDocument()
    expect(api.connect).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Upload ZIP' })).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Choose ZIP' })).not.toBeInTheDocument()
    const picker = vi.spyOn(screen.getByLabelText('Choose process ZIP') as HTMLInputElement, 'click')
    fireEvent.click(screen.getByRole('button', { name: 'Upload ZIP' }))
    expect(picker).toHaveBeenCalledOnce()
    expect(api.upload).not.toHaveBeenCalled()
    expect(store).not.toHaveBeenCalled()
  })

  it('reports a failed session capability without enabling uploads', async () => {
    const api = client({ capabilities: vi.fn().mockRejectedValue(new Error('请重新Sign in')) })
    render(<ImportTasksPanel client={api} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('请重新Sign in')
    expect(screen.queryByRole('button', { name: 'Upload ZIP' })).not.toBeInTheDocument()
  })

  it('separates browser transfer progress from durable receipt and worker processing', async () => {
    let resolveUpload!: (receipt: { import_job_id: string; status: 'received'; total_files: number }) => void
    const api = client({ listJobs:vi.fn().mockResolvedValue({jobs:[job],total:1,page:1,page_size:20}), upload: vi.fn((_file, _source, progress) => {
      progress(25, 100)
      return new Promise<ImportReceipt>(resolve => { resolveUpload = resolve })
    }) })
    await connect(api)
    fireEvent.change(screen.getByLabelText('Source group (optional)'), { target: { value: 'test-source' } })
    const file = new File(['zip'], 'processes.zip', { type: 'application/zip' })
    fireEvent.change(screen.getByLabelText('Choose process ZIP'), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: 'Upload ZIP' }))
    expect(await screen.findByRole('progressbar', { name: 'Browser ZIP upload' })).toHaveAttribute('value', '25')
    expect(screen.queryByLabelText('Import task details')).not.toBeInTheDocument()
    await act(async () => resolveUpload({ import_job_id: 'job_test', status: 'received', total_files: 2 }))
    expect(await screen.findByText('Converting your files…')).toBeVisible()
    expect(screen.queryByRole('progressbar', { name: 'Browser ZIP upload' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Import task details')).not.toBeInTheDocument()
    expect(api.upload).toHaveBeenCalledWith(file, 'test-source', expect.any(Function))
  })

  it('rejects an oversized or wrong extension file before sending', async () => {
    const api = client()
    await connect(api)
    fireEvent.change(screen.getByLabelText('Choose process ZIP'), { target: { files: [new File(['text'], 'file.txt')] } })
    expect(screen.getByRole('alert')).toHaveTextContent('Choose a ZIP archive')
    const large = new File([new Uint8Array(1024 * 1024 + 1)], 'large.zip')
    fireEvent.change(screen.getByLabelText('Choose process ZIP'), { target: { files: [large] } })
    expect(screen.getByRole('alert')).toHaveTextContent('no larger than')
    expect(api.upload).not.toHaveBeenCalled()
  })

  it('restores server tasks after remount, without local task storage', async () => {
    const api = client({ hasToken: vi.fn().mockReturnValue(true), listJobs: vi.fn().mockResolvedValue({ jobs: [{ ...job, status: 'awaiting_description', polling_required: false }], total: 1, page: 1, page_size: 20 }) })
    const view = render(<ImportTasksPanel client={api} />)
    expect(await screen.findByText('processes.zip')).toBeVisible()
    view.unmount()
    render(<ImportTasksPanel client={api} />)
    expect(await screen.findByText('processes.zip')).toBeVisible()
    expect(api.listJobs).toHaveBeenCalledTimes(2)
  })

  it('only shows retry for backend-granted eligibility', async () => {
    const api = client({ listJobs: vi.fn().mockResolvedValue({ jobs: [{ ...job, status: 'completed_with_issues', completed:2, pending:0, failed:1, polling_required: false }], total: 1, page: 1, page_size: 20 }),
      getJob: vi.fn().mockResolvedValue({ ...job, status: 'completed_with_issues', completed: 2, pending: 0, polling_required: false }),
      getItems: vi.fn().mockResolvedValue({ items: [item, { ...item, item_id: 'item_two', relative_path: 'bad.bpmn', can_retry: false }], total: 2, page: 1, page_size: 20 }),
    })
    await connect(api)
    fireEvent.click(await screen.findByRole('button', { name: 'View task job_test' }))
    const retry = await screen.findByRole('button', { name: 'Retry' })
    expect(screen.getAllByRole('button', { name: 'Retry' })).toHaveLength(1)
    fireEvent.click(retry)
    await waitFor(() => expect(api.retryItem).toHaveBeenCalledWith('job_test', 'item_one'))
  })

  it('does not poll terminal task lists', async () => {
    const api = client({ listJobs: vi.fn().mockResolvedValue({ jobs: [{ ...job, status: 'awaiting_description', polling_required: false }], total: 1, page: 1, page_size: 20 }) })
    await connect(api)
    await screen.findByText('processes.zip')
    vi.useFakeTimers()
    await act(async () => { vi.advanceTimersByTime(12_000) })
    expect(api.listJobs).toHaveBeenCalledTimes(1)
  })
})
