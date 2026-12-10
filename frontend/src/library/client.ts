import type { BaselineCapabilities, ImportCapabilities, ImportItemsPage, ImportJob, ImportJobsPage, ImportReceipt, LibraryProcessesPage } from './types'
import type { ProcessModelDetail } from '../workbench/types'
import { authHeaders, checkSession, isSessionActive, trackRequest } from '../auth/transport'

const baseUrl = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')
// Runtime-only controlled access. Never write the shared token to storage or bundles.
let accessToken = ''

export class LibraryApiError extends Error {
  readonly status: number
  constructor(message: string, status = 0) { super(message); this.name = 'LibraryApiError'; this.status = status }
}

function messageFor(payload: unknown, fallback: string): string {
  const detail = (payload as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object' && 'message' in detail && typeof detail.message === 'string') return detail.message
  return fallback
}

async function request<T>(path: string, token: string | null = accessToken, method = 'GET'): Promise<T> {
  if (token === '' && !isSessionActive()) throw new LibraryApiError('Please sign in.', 401)
  const controller = new AbortController()
  const untrack = trackRequest(() => controller.abort())
  const timeout = window.setTimeout(() => controller.abort(), 30_000)
  try {
    const response = await fetch(`${baseUrl}/v1/process-libraries${path}`, {
      method, credentials: 'include', headers: { ...(token && !isSessionActive() ? { 'X-Upload-Token': token } : {}), ...authHeaders(method) }, signal: controller.signal,
    })
    const payload: unknown = await response.json().catch(() => null)
    if (!response.ok) { checkSession(response.status); throw new LibraryApiError(messageFor(payload, 'The library service is unavailable.'), response.status) }
    return payload as T
  } catch (error) {
    if (error instanceof LibraryApiError) throw error
    throw new LibraryApiError('The import service could not be reached. Check the connection and refresh.')
  } finally { window.clearTimeout(timeout); untrack() }
}

export const libraryClient = {
  baselineCapabilities: () => request<BaselineCapabilities>('/baseline/capabilities', null),
  listBaselineProcesses: (q = '', status = '', page = 1) => request<LibraryProcessesPage>(`/baseline/processes?q=${encodeURIComponent(q)}&status=${encodeURIComponent(status)}&page=${page}`, null),
  getBaselineProcess: (processId: string, assetId: string) => request<ProcessModelDetail>(`/baseline/processes/${encodeURIComponent(processId)}?asset_id=${encodeURIComponent(assetId)}`, null),
  hasToken: () => isSessionActive() || Boolean(accessToken),
  listProcesses: (q = '', status = '', page = 1) => request<LibraryProcessesPage>(`/default/processes?q=${encodeURIComponent(q)}&status=${encodeURIComponent(status)}&page=${page}`),
  getProcess: (processId: string, versionId: string) => request<ProcessModelDetail>(`/default/processes/${encodeURIComponent(processId)}/versions/${encodeURIComponent(versionId)}`),
  retryProcess: (processId: string, versionId: string) => request(`/default/processes/${encodeURIComponent(processId)}/versions/${encodeURIComponent(versionId)}/retry`, accessToken, 'POST'),
  deleteProcess: (processId: string, versionId: string) => request(`/default/processes/${encodeURIComponent(processId)}/versions/${encodeURIComponent(versionId)}`, accessToken, 'DELETE'),
  disconnect: () => { accessToken = '' },
  async connect(token: string): Promise<ImportCapabilities> {
    const capabilities = await request<ImportCapabilities>('/default/import-capabilities', token)
    if (capabilities?.library_id !== 'default' || capabilities.mode !== 'controlled_shared_token' || !capabilities.max_zip_bytes) {
      throw new LibraryApiError('The backend returned unsupported import capabilities.')
    }
    accessToken = token
    return capabilities
  },
  capabilities: () => request<ImportCapabilities>('/default/import-capabilities'),
  listJobs: (page = 1) => request<ImportJobsPage>(`/imports?page=${page}&page_size=20`),
  getJob: (jobId: string) => request<ImportJob>(`/imports/${encodeURIComponent(jobId)}`),
  getItems: (jobId: string, page = 1) => request<ImportItemsPage>(`/imports/${encodeURIComponent(jobId)}/items?page=${page}&page_size=20`),
  retryItem: (jobId: string, itemId: string) => request(`/imports/${encodeURIComponent(jobId)}/items/${encodeURIComponent(itemId)}/retry`, accessToken, 'POST'),
  upload(file: File, sourceGroup: string, onProgress: (loaded: number, total: number) => void): Promise<ImportReceipt> {
    return new Promise((resolve, reject) => {
      if (!isSessionActive() && !accessToken) { reject(new LibraryApiError('Please sign in.', 401)); return }
      const xhr = new XMLHttpRequest()
      const untrack = trackRequest(() => xhr.abort())
      xhr.onloadend = untrack
      xhr.open('POST', `${baseUrl}/v1/process-libraries/default/imports`)
      xhr.withCredentials = true
      xhr.timeout = 330_000
      xhr.setRequestHeader('Content-Type', 'application/zip')
      if (isSessionActive()) { for (const [name, value] of Object.entries(authHeaders('POST'))) xhr.setRequestHeader(name, value) }
      else xhr.setRequestHeader('X-Upload-Token', accessToken)
      xhr.setRequestHeader('X-Import-Source', sourceGroup)
      xhr.setRequestHeader('X-Archive-Name', encodeURIComponent(file.name))
      xhr.upload.onprogress = (event) => onProgress(event.loaded, event.lengthComputable ? event.total : file.size)
      xhr.onload = () => {
        let payload: unknown = null
        try { payload = JSON.parse(xhr.responseText) } catch { /* A non-JSON response is an explicit error. */ }
        if (xhr.status < 200 || xhr.status >= 300) {
          checkSession(xhr.status)
          reject(new LibraryApiError(messageFor(payload, 'The archive could not be received.'), xhr.status)); return
        }
        if (!payload || typeof (payload as ImportReceipt).import_job_id !== 'string') {
          reject(new LibraryApiError('The server did not return an import task ID.')); return
        }
        resolve(payload as ImportReceipt)
      }
      xhr.onerror = () => reject(new LibraryApiError('Upload connection failed. Reconnect and check saved tasks before trying again.'))
      xhr.ontimeout = () => reject(new LibraryApiError('Upload timed out. Check saved tasks before trying again.'))
      xhr.onabort = () => reject(new LibraryApiError('The upload was interrupted.'))
      xhr.send(file)
    })
  },
}

export type LibraryClient = typeof libraryClient
