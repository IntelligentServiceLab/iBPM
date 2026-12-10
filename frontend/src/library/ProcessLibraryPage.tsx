import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import './ProcessLibraryPage.css'
import ImportTasksPanel from './ImportTasksPanel'
import ProcessList from './ProcessList'
import type { ProcessModelDetail } from '../workbench/types'
import { libraryClient } from './client'
import { useAccount } from '../auth/context'
import StatusFilter from './StatusFilter'

const VIEWS = ['processes', 'imports'] as const
const SCOPES = ['mine', 'public'] as const
type View = typeof VIEWS[number]
type Scope = typeof SCOPES[number]

export default function ProcessLibraryPage({ onOpen }: { onOpen?: (detail: ProcessModelDetail) => void | Promise<void> }) {
  const importsEnabled = useAccount().user?.imports_enabled !== false
  const [view, setView] = useState<View>('processes')
  const [scope, setScope] = useState<Scope>(importsEnabled ? 'mine' : 'public')
  const viewRefs = useRef<Array<HTMLButtonElement | null>>([])
  const scopeRefs = useRef<Array<HTMLButtonElement | null>>([])
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [revision, setRevision] = useState(0)
  const [publicReady, setPublicReady] = useState(false)
  const [publicError, setPublicError] = useState('')
  useEffect(() => {
    let live = true
    libraryClient.baselineCapabilities().then(value => {
      if (!live) return
      setPublicReady(Boolean(value.enabled))
      if (!value.enabled) setPublicError('Public examples are unavailable.')
    })
      .catch(() => { if (live) setPublicError('Public examples are unavailable. Refresh to try again.') })
    return () => { live = false }
  }, [])
  const changeView = (next: View) => { setView(next) }
  const changeScope = (next: Scope) => { if (next !== scope) { setScope(next); setQuery(''); setStatus(''); setRevision(0) } }
  const keys = (event: KeyboardEvent<HTMLButtonElement>, index: number, group: 'views' | 'scopes') => {
    let next = index
    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') next = 1 - index
    else if (event.key === 'Home') next = 0
    else if (event.key === 'End') next = 1
    else return
    event.preventDefault()
    if (group === 'views') { changeView(VIEWS[next]); viewRefs.current[next]?.focus() }
    else { changeScope(SCOPES[next]); scopeRefs.current[next]?.focus() }
  }
  return <section className={importsEnabled ? 'library-page' : 'library-page library-browse'} aria-labelledby="process-library-heading"><div className="library-content">
    <div className="library-heading"><div><h1 id="process-library-heading" tabIndex={-1}>Process Library</h1><p>Browse and manage your processes.</p></div></div>
    {importsEnabled && <div className="library-navigation-row library-tabs" role="tablist" aria-label="Library sections">
      {VIEWS.map((value, index) => <button key={value} type="button" role="tab" id={`library-view-${value}`}
        aria-controls={`library-panel-${value}`} aria-selected={view === value} tabIndex={view === value ? 0 : -1}
        ref={element => { viewRefs.current[index] = element }} onKeyDown={event => keys(event, index, 'views')}
        onClick={() => changeView(value)}>{index === 0 ? 'Processes' : 'Import tasks'}</button>)}
    </div>}
    <div role={importsEnabled ? 'tabpanel' : undefined} id="library-panel-processes" aria-labelledby={importsEnabled ? 'library-view-processes' : undefined} hidden={view !== 'processes'}>
      {view === 'processes' && <>
        <div className="library-browser-toolbar"><div className="library-scope-tabs" role="tablist" aria-label="Process categories">
          {SCOPES.map((value, index) => <button key={value} type="button" role="tab" id={`library-scope-${value}`}
            aria-controls={`library-category-${value}`} aria-selected={scope === value} tabIndex={scope === value ? 0 : -1}
            ref={element => { scopeRefs.current[index] = element }} onKeyDown={event => keys(event, index, 'scopes')}
            onClick={() => changeScope(value)}>{index === 0 ? 'My processes' : 'Public examples'}</button>)}
        </div>
        <div className="library-filters">
          <label className="library-search"><span className="visually-hidden">Search processes</span><input type="search" placeholder="Search processes…" value={query} onChange={event => setQuery(event.target.value)} /></label>
          {importsEnabled && <StatusFilter value={status} onChange={setStatus} />}
          <button type="button" className="library-text-button" onClick={() => setRevision(value => value + 1)}>Refresh</button>
        </div></div>
        {SCOPES.map(value => <div key={value} role="tabpanel" id={`library-category-${value}`} aria-labelledby={`library-scope-${value}`} hidden={scope !== value}>
          {scope === value && (value === 'mine' ? <ProcessList key={JSON.stringify([scope,query,status])} source="library" query={query} status={status} revision={revision} onOpen={onOpen} />
            : publicReady ? <ProcessList key={JSON.stringify([scope,query,status])} source="baseline" query={query} status={status} revision={revision} onOpen={onOpen} />
            : <p role="status">{publicError || 'Loading public examples…'}</p>)}
        </div>)}
      </>}
    </div>
    {importsEnabled && <div role="tabpanel" id="library-panel-imports" aria-labelledby="library-view-imports" hidden={view !== 'imports'}><ImportTasksPanel /></div>}
  </div></section>
}
