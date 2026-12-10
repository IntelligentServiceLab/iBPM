import { afterEach, describe, expect, it, vi } from 'vitest'
import { libraryClient } from './client'

afterEach(() => { libraryClient.disconnect(); vi.unstubAllGlobals() })

describe('P2 library client', () => {
  it('allows baseline reads without sending the upload token', async () => {
    const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ library_id: 'baseline', enabled: true }) })
    vi.stubGlobal('fetch', fetch)
    await libraryClient.baselineCapabilities()
    await libraryClient.listBaselineProcesses('invoice', 'ready', 2)
    expect(fetch.mock.calls[0][1].headers).toEqual({})
    expect(fetch.mock.calls[1][0]).toContain('/baseline/processes?q=invoice&status=ready&page=2')
    await expect(libraryClient.listProcesses()).rejects.toThrow('Please sign in.')
  })
  it('does not treat a failed connection as access', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 401, json: async () => ({ detail: 'Invalid token' }) }))
    await expect(libraryClient.connect('wrong')).rejects.toThrow('Invalid token')
    expect(libraryClient.hasToken()).toBe(false)
  })

  it('sends runtime credentials to protected reads and decodes structured failures', async () => {
    const fetch = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => ({ library_id: 'default', mode: 'controlled_shared_token', max_zip_bytes: 1000 }) })
      .mockResolvedValueOnce({ ok: false, status: 429, json: async () => ({ detail: { code: 'busy', message: 'Import capacity is busy' } }) })
    vi.stubGlobal('fetch', fetch)
    await libraryClient.connect('runtime-token')
    await expect(libraryClient.listJobs()).rejects.toThrow('Import capacity is busy')
    expect(fetch.mock.calls[1][1].headers).toEqual({ 'X-Upload-Token': 'runtime-token' })
  })

  it('streams the selected ZIP via XHR with distinct transmission progress', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ library_id: 'default', mode: 'controlled_shared_token', max_zip_bytes: 1000 }) }))
    const headers: Record<string, string> = {}
    const send = vi.fn()
    class TestXHR {
      static instances: TestXHR[] = []
      upload = { onprogress: (_event: object) => {} }
      onload = () => {}
      responseText = '{"import_job_id":"job_one","status":"received","total_files":1}'
      status = 202
      constructor() { TestXHR.instances.push(this) }
      open = vi.fn()
      setRequestHeader(name: string, value: string) { headers[name] = value }
      send = send
    }
    vi.stubGlobal('XMLHttpRequest', TestXHR)
    await libraryClient.connect('runtime-token')
    const file = new File(['zip'], 'processes.zip')
    const progress = vi.fn()
    const pending = libraryClient.upload(file, 'source-one', progress)
    const xhr = TestXHR.instances[0]
    xhr.upload.onprogress({ loaded: 2, total: 3, lengthComputable: true })
    expect(progress).toHaveBeenCalledWith(2, 3)
    expect(send).toHaveBeenCalledWith(file)
    expect(headers['Content-Type']).toBe('application/zip')
    expect(headers['X-Import-Source']).toBe('source-one')
    xhr.onload()
    await expect(pending).resolves.toMatchObject({ import_job_id: 'job_one', status: 'received' })
  })
})
