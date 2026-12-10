import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { libraryClient, type LibraryClient } from './client'
import { randomUuid } from '../browserCrypto'
import type { ImportCapabilities, ImportItemsPage, ImportJob, ImportJobsPage } from './types'

interface Props { client?: LibraryClient }

function importStatus(value: string): string {
  return ({ receiving: 'Receiving upload', received: 'Queued', processing: 'Converting',
    retry_pending: 'Retry queued', awaiting_description: 'Awaiting description',
    completed_with_issues: 'Completed with issues', rejected: 'Rejected',
    unsupported: 'Unsupported', failed: 'Failed', skipped: 'Reused', ready: 'Ready', deleted: 'Deleted', completed: 'Completed',
    pending_description: 'Awaiting description', describing: 'Generating description', pending_index: 'Awaiting index', indexing: 'Indexing' } as Record<string, string>)[value] || value
}

const bytes = (value: number) => value >= 1024 * 1024 ? `${(value / 1024 / 1024).toFixed(1)} MB` : `${(value / 1024).toFixed(1)} KB`
const hasIssues = (job: ImportJob) => job.failed > 0 || job.unsupported > 0 || ['rejected', 'failed', 'completed_with_issues'].includes(job.status)
const attentionCount = (job: ImportJob) => Math.min(job.total_files, Math.max(job.failed + job.unsupported, job.pipeline_failed || 0))
const convertedCount = (job: ImportJob) => Math.max(0, job.completed - attentionCount(job))
const isFinished = (job: ImportJob) => ['rejected', 'failed'].includes(job.status) || (job.status !== 'receiving' && job.total_files > 0 && job.pending === 0 && job.completed >= job.total_files)
const isConverted = (job: ImportJob) => !hasIssues(job) && job.pending === 0 && job.total_files > 0 && job.completed >= job.total_files

export default function ImportTasksPanel({ client = libraryClient }: Props) {
  const [capabilities, setCapabilities] = useState<ImportCapabilities | null>(null)
  const [sourceGroup, setSourceGroup] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [uploading, setUploading] = useState(false)
  const [uploadProgress, setUploadProgress] = useState(0)
  const [receiptId, setReceiptId] = useState('')
  const [error, setError] = useState('')
  const [paused, setPaused] = useState(false)
  const [acknowledged, setAcknowledged] = useState<Set<string>>(() => new Set())
  const [jobs, setJobs] = useState<ImportJobsPage | null>(null)
  const [page, setPage] = useState(1)
  const [selectedId, setSelectedId] = useState('')
  const [selected, setSelected] = useState<ImportJob | null>(null)
  const [itemPage, setItemPage] = useState(1)
  const [items, setItems] = useState<ImportItemsPage | null>(null)
  const [retrying, setRetrying] = useState('')
  const fileRef = useRef<HTMLInputElement>(null)
  const requestId = useRef(0)

  useEffect(() => () => { requestId.current++ }, [])

  const fail = useCallback((reason: unknown) => {
    setError(reason instanceof Error ? reason.message : 'The import service is unavailable.')
    setPaused(true)
  }, [])

  useEffect(() => {
    let active = true
    client.capabilities().then(value => { if (active) setCapabilities(value) }).catch(reason => {
      if (active) fail(reason)
    })
    return () => { active = false }
  }, [client, fail])

  const refresh = useCallback(async () => {
    const current = ++requestId.current
    try {
      const [nextJobs, nextJob, nextItems] = await Promise.all([
        client.listJobs(page), selectedId ? client.getJob(selectedId) : Promise.resolve(null),
        selectedId ? client.getItems(selectedId, itemPage) : Promise.resolve(null),
      ])
      if (current !== requestId.current) return
      setJobs(nextJobs); setSelected(nextJob); setItems(nextItems)
    } catch (reason) { if (current === requestId.current) fail(reason) }
  }, [client, page, selectedId, itemPage, fail])

  useEffect(() => { if (capabilities) void refresh() }, [capabilities, refresh])
  useEffect(() => {
    if (!capabilities || paused || (!jobs?.jobs.some(job => job.polling_required) && !selected?.polling_required)) return
    const timer = window.setTimeout(() => { void refresh() }, 3000)
    return () => window.clearTimeout(timer)
  }, [capabilities, paused, jobs, selected, refresh])

  const chooseFile = (next: File | undefined) => {
    if (!next || !capabilities || uploading) return
    if (!next.name.toLowerCase().endsWith('.zip')) { setError('Choose a ZIP archive.'); return }
    if (next.size > capabilities.max_zip_bytes) { setError(`Choose a ZIP no larger than ${bytes(capabilities.max_zip_bytes)}.`); return }
    setFile(next); setReceiptId(''); setUploadProgress(0); setError('')
  }

  const upload = async (event: FormEvent) => {
    event.preventDefault()
    if (!file || !capabilities) return
    setUploading(true); setUploadProgress(0); setError(''); setReceiptId('')
    try {
      const receipt = await client.upload(file, sourceGroup || `batch-${randomUuid()}`, (loaded, total) => setUploadProgress(total ? Math.min(100, Math.round(100 * loaded / total)) : 0))
      setReceiptId(receipt.import_job_id); setSelectedId(receipt.import_job_id); setItemPage(1)
      setPage(1); setPaused(false)
      setJobs(await client.listJobs(1))
    } catch (reason) { fail(reason) }
    finally { setUploading(false) }
  }

  const retry = async (itemId: string) => {
    setRetrying(itemId); setError('')
    try { await client.retryItem(selectedId, itemId); setPaused(false); await refresh() }
    catch (reason) { fail(reason) }
    finally { setRetrying('') }
  }

  return <section aria-label="ZIP imports and saved tasks" className="library-tasks">
    {error && <div className="library-error" role="alert">{error}</div>}
    {!capabilities ? <section className="library-import-card"><p role="status">Loading import service…</p></section> : <>
      <section className="library-import-card library-upload-card" aria-labelledby="library-batch-heading">
        <h2 id="library-batch-heading">Import processes</h2>
        <p>Upload a ZIP containing BPMN, DOT or GV files. Up to {capabilities.max_files.toLocaleString()} files, maximum {bytes(capabilities.max_zip_bytes)}.</p>
        <form onSubmit={upload}>
          <details className="library-advanced"><summary>Advanced options</summary><label htmlFor="library-source-group">Source group (optional)</label>
          <input id="library-source-group" value={sourceGroup} onChange={event => setSourceGroup(event.target.value)} pattern="[A-Za-z0-9][A-Za-z0-9._-]{0,79}" maxLength={80} placeholder="Import as a separate batch" disabled={uploading} aria-describedby="library-source-help" />
          <p id="library-source-help" className="library-field-help">Reuse a source group and file path only when updating the same source.</p></details>
          <input ref={fileRef} className="visually-hidden" type="file" accept=".zip,application/zip" disabled={uploading} aria-label="Choose process ZIP" onChange={event => { chooseFile(event.target.files?.[0]); event.target.value = '' }} />
          <div className="library-dropzone" onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); chooseFile(event.dataTransfer.files[0]) }}>
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 16H6a4 4 0 0 1-.7-7.94A6 6 0 0 1 17 6.5a4.75 4.75 0 0 1 1 9.4M12 21V11m-4 4 4-4 4 4" /></svg>
            <strong>{file ? file.name : 'Select a process archive'}</strong>
            <span>{file ? `${bytes(file.size)} · Click Upload ZIP to start.` : 'Drop a ZIP here or click Upload ZIP to select a file.'}</span>
            <button type={file ? 'submit' : 'button'} className="primary-button" disabled={uploading}
              onClick={() => { if (!file) fileRef.current?.click() }}>{uploading ? 'Uploading…' : 'Upload ZIP'}</button>
          </div>
        </form>
        {uploading && <div className="library-upload-progress" role="status">
          <label htmlFor="library-upload-progress">{uploadProgress === 100 ? 'Upload sent. Waiting for server confirmation.' : `Upload progress · ${uploadProgress}%`}</label>
          <progress id="library-upload-progress" aria-label="Browser ZIP upload" max={100} value={uploadProgress} />
        </div>}
        {receiptId && <div className="library-receipt" hidden><code>{receiptId}</code></div>}
      </section>

      <section className="library-import-card library-job-list" aria-label="Saved import tasks">
        <div className="library-section-heading"><h2>Import results</h2></div>
        {!jobs ? <p role="status">Loading tasks…</p> : <div className="library-import-notices">
          {jobs.jobs.filter(job => !acknowledged.has(job.import_job_id)).map(job => <div className="library-import-notice" key={job.import_job_id}>
            <div className="library-import-notice-copy" role="status">
              <span className="library-import-archive">{job.archive_name}</span>
              <strong>{!isFinished(job) ? 'Converting your files…' : isConverted(job) ? 'Conversion complete' : 'Conversion finished'}</strong>
              <p>{!isFinished(job) ? 'This may take a little while.' : isConverted(job)
                ? `${convertedCount(job)} ${convertedCount(job) === 1 ? 'file' : 'files'} converted successfully.`
                : attentionCount(job) > 0 ? `${convertedCount(job)} converted · ${attentionCount(job)} need attention.` : 'The import needs attention.'}</p>
            </div>
            <div className="library-import-notice-actions">
              {!isFinished(job) ? <span className="library-import-spinner" role="img" aria-label="Conversion in progress" /> : <>
                {hasIssues(job) && <button type="button" className="library-text-button" aria-label={`View task ${job.import_job_id}`} onClick={() => { setSelectedId(job.import_job_id); setItemPage(1); setPaused(false) }}>View issues</button>}
                <button type="button" role="checkbox" aria-checked="false" className="library-converted" aria-label={`Acknowledge conversion of ${job.archive_name}`} onClick={() => {
                  setAcknowledged(previous => new Set([...previous, job.import_job_id]))
                  if (selectedId === job.import_job_id) setSelectedId('')
                }}><span aria-hidden="true">✓</span></button>
              </>}
            </div>
          </div>)}
          {jobs.jobs.every(job => acknowledged.has(job.import_job_id)) && <p>No pending imports.</p>}
        </div>}
        {paused && <button type="button" className="library-text-button" onClick={() => { setError(''); setPaused(false); void refresh() }}>Try again</button>}
        {jobs && jobs.total > jobs.page_size && <div className="library-pagination"><button type="button" disabled={page === 1} onClick={() => setPage(page - 1)}>Previous tasks</button><span>Page {page}</span><button type="button" disabled={page * jobs.page_size >= jobs.total} onClick={() => setPage(page + 1)}>Next tasks</button></div>}
      </section>

      {selected && hasIssues(selected) && <section className="library-import-card library-job-details" aria-label="Import task details">
        <div className="library-section-heading"><div><h2>{selected.archive_name}</h2><details><summary>Task details</summary><code>{selected.import_job_id}</code></details></div><span className={`library-state ${selected.status}`}>{importStatus(selected.status)}</span></div>
        <label htmlFor="library-processing-progress">Server processing · {selected.completed} of {selected.total_files} files checked</label>
        <progress id="library-processing-progress" aria-label="Server file processing" max={Math.max(1, selected.total_files)} value={selected.completed} />
        <dl className="library-task-counts">{[
          ['Saved', selected.saved], ['Pending', selected.pending],
          ['Awaiting description', selected.awaiting_description], ['Unsupported', selected.unsupported],
          ['Failed', selected.failed],
        ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
        <p className="library-field-help">{capabilities.indexing_enabled ? 'Processes are searchable after descriptions and indexing are complete.' : 'Converted processes await descriptions before they can be indexed for search.'}</p>
        {selected.error_message && <p className="library-error">{selected.error_message}</p>}
        {items && <><div className="library-table-scroll"><table className="library-table">
          <thead><tr><th>Source file</th><th>Stage</th><th>Details</th><th><span className="visually-hidden">Retry actions</span></th></tr></thead>
          <tbody>{items.items.map(item => <tr key={item.item_id}><td>{item.relative_path}<small>{item.file_format.toUpperCase()} · {bytes(item.byte_size)}</small></td>
            <td><span className={`library-state ${item.status}`}>{importStatus(item.processing_status || item.status)}</span></td>
            <td>{item.error_message || (item.status === 'skipped' ? 'The existing source version was reused.' : item.warnings.join(' · ') || '—')}{item.version_id && <small>Version {item.version_id}</small>}</td>
            <td>{item.can_retry && <button type="button" className="secondary-button compact" disabled={Boolean(retrying)} onClick={() => void retry(item.item_id)}>{retrying === item.item_id ? 'Queuing…' : 'Retry'}</button>}</td>
          </tr>)}</tbody></table></div>
          {items.total > items.page_size && <div className="library-pagination"><button type="button" disabled={itemPage === 1} onClick={() => setItemPage(itemPage - 1)}>Previous files</button><span>Page {itemPage}</span><button type="button" disabled={itemPage * items.page_size >= items.total} onClick={() => setItemPage(itemPage + 1)}>Next files</button></div>}
        </>}
      </section>}
    </>}
  </section>
}
