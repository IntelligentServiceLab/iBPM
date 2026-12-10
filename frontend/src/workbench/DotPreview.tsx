import { useEffect, useState } from 'react'
import { renderDot } from './dotRenderer'
import type { ProcessModelDetail } from './types'

interface DotPreviewProps { artifact: ProcessModelDetail; onClose: () => void }

export default function DotPreview({ artifact, onClose }: DotPreviewProps) {
  const [attempt, setAttempt] = useState(0)
  const [svg, setSvg] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const dot = artifact.preview_representation?.content || artifact.source_representation.content
  const downloadSource = () => {
    const extension = artifact.process_id.toLowerCase().endsWith('.dot') ? 'dot' : 'gv'
    const url = URL.createObjectURL(new Blob([artifact.source_representation.content], { type: 'text/vnd.graphviz;charset=utf-8' }))
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = artifact.process_id.match(/\.(dot|gv)$/i) ? artifact.process_id : `${artifact.process_id}.${extension}`
    anchor.click()
    URL.revokeObjectURL(url)
  }

  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    setSvg('')
    void renderDot(dot).then((output) => { if (active) setSvg(output) })
      .catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : 'DOT rendering failed.') })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [dot, attempt])

  return <section className="dot-preview" aria-labelledby="dot-preview-title">
    <header className="dot-preview-heading">
      <div><span className="panel-kicker">READ-ONLY FALLBACK</span><h1 id="dot-preview-title">{artifact.process_id}</h1></div>
      <button className="secondary-button" type="button" onClick={onClose}>Back to current draft</button>
    </header>
    <div className="artifact-badges"><span>Workflow graph</span><span>DOT/GV source</span><span>Read only</span></div>
    <div className="dot-stage" aria-live="polite">
      {loading && <div className="preview-state"><span className="preview-spinner" /><strong>Rendering the process diagram...</strong><p>Graphviz is loaded only when this fallback is needed.</p></div>}
      {!loading && error && <div className="preview-state preview-error" role="alert"><strong>The diagram could not be rendered.</strong><p>{error}</p><div><button className="secondary-button" type="button" onClick={() => setAttempt((value) => value + 1)}>Retry preview</button><button className="secondary-button" type="button" onClick={downloadSource}>Download original GV</button></div></div>}
      {!loading && svg && <div className="dot-svg" dangerouslySetInnerHTML={{ __html: svg }} />}
    </div>
    <footer className="dot-preview-footer"><span>The original repository file remains unchanged.</span><button className="secondary-button" type="button" onClick={downloadSource}>Download original GV</button></footer>
  </section>
}
