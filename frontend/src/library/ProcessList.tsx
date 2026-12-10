import { useEffect, useState } from 'react'
import { libraryClient } from './client'
import type { LibraryProcessesPage, LibraryProcess } from './types'
import type { ProcessModelDetail } from '../workbench/types'
import { processStatus } from './processStatus'
import { useAccount } from '../auth/context'
import DeleteProcessDialog from './DeleteProcessDialog'

interface Props {
  source?: 'baseline' | 'library'
  onOpen?: (detail: ProcessModelDetail) => void | Promise<void>
  query: string
  status: string
  revision: number
}

export default function ProcessList({ onOpen, source = 'library', query, status, revision }: Props) {
  const importsEnabled = useAccount().user?.imports_enabled !== false
  const columns = importsEnabled ? ['Process name', 'Type', 'Status', 'Actions'] : ['Process name', 'Type', 'Actions']
  const [page, setPage] = useState(1)
  const [refresh, setRefresh] = useState(0)
  const [result, setResult] = useState<{ key: string; data: LibraryProcessesPage } | null>(null)
  const [failure, setFailure] = useState<{ key: string; message: string } | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<LibraryProcess | null>(null)
  const [deleteError, setDeleteError] = useState('')
  const requestKey = JSON.stringify([source, query, status, page, revision, refresh])
  const data = result?.key === requestKey ? result.data : null
  const loadError = failure?.key === requestKey ? failure.message : ''
  useEffect(() => {
    let live = true
    const timer = window.setTimeout(() => {
      const load = source === 'baseline' ? libraryClient.listBaselineProcesses : libraryClient.listProcesses
      load(query, status, page).then(value => {
        if (live) setResult({ key: requestKey, data: value })
      }).catch(() => { if (live) setFailure({ key: requestKey, message: 'The process list could not be loaded. Refresh to try again.' }) })
    }, 150)
    return () => { live = false; window.clearTimeout(timer) }
  }, [query, status, page, refresh, revision, source, requestKey])

  async function open(item: LibraryProcess) {
    setBusy(true)
    try {
      const detail = source === 'baseline'
        ? await libraryClient.getBaselineProcess(item.process_id, item.asset_id!)
        : await libraryClient.getProcess(item.process_id, item.version_id!)
      if (!detail.editor_representation) { setError('BPMN preview is unavailable for this source. The original file is retained.'); return }
      await onOpen?.(detail)
    } catch { setError('This process could not be opened. Your workspace has been kept.') }
    finally { setBusy(false) }
  }
  async function retry(item: LibraryProcess) {
    setBusy(true)
    try { await libraryClient.retryProcess(item.process_id, item.version_id!); setRefresh((n) => n + 1) }
    catch { setError('This task could not be retried. Refresh its status.') }
    finally { setBusy(false) }
  }
  async function remove(item: LibraryProcess) {
    setBusy(true)
    setDeleteError('')
    try {
      await libraryClient.deleteProcess(item.process_id, item.version_id!)
      setDeleteTarget(null)
      setPage(1)
      setRefresh(n => n + 1)
    } catch (error) { setDeleteError(error instanceof Error ? error.message : 'This process could not be deleted. Please try again.') }
    finally { setBusy(false) }
  }
  return <>
    <p className="library-result-count" role="status">{data ? `${data.total.toLocaleString()} ${data.total === 1 ? 'process' : 'processes'}` : loadError ? 'Process count unavailable.' : 'Loading processes…'}</p>
    {loadError && <p className="library-error" role="alert">{loadError}</p>}
    {error && <p className="library-error" role="alert">{error}</p>}
    <div className="library-table-scroll"><table className="library-table">
      <caption className="visually-hidden">Process library list</caption>
      <thead><tr>{columns.map((label) => <th key={label}>{label}</th>)}</tr></thead>
      <tbody>{data?.items.map((item) => {
        const state = processStatus(item)
        return <tr key={item.process_id}>
        <td>{item.title}{source === 'library' && item.description?.trim() &&
          <div className="library-process-description">{item.description}</div>}</td>
        <td>{item.format === 'bpmn_xml' ? 'BPMN' : item.format === 'dot' ? 'DOT' : item.format}</td>
        {importsEnabled && <td><span className={`library-state ${state.value}`}>{state.label}</span></td>}
        <td><button className="library-text-button" type="button" disabled={busy || !onOpen} onClick={() => void open(item)}>Open</button>
          {source !== 'baseline' && <button className="library-text-button library-delete-button" type="button" disabled={busy} onClick={() => { setDeleteError(''); setDeleteTarget(item) }}>Delete</button>}
          {importsEnabled && source !== 'baseline' && item.can_retry && <button className="library-text-button" type="button" disabled={busy} onClick={() => void retry(item)}>Retry</button>}</td>
      </tr>})}</tbody>
    </table></div>
    {data?.items.length === 0 && <p>No processes yet.</p>}
    <div className="library-pagination"><button type="button" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
      <span>Page {page}</span><button type="button" disabled={!data || page * data.page_size >= data.total} onClick={() => setPage(page + 1)}>Next</button></div>
    {deleteTarget && <DeleteProcessDialog title={deleteTarget.title} busy={busy} error={deleteError}
      onCancel={() => setDeleteTarget(null)} onConfirm={() => void remove(deleteTarget)} />}
  </>
}
