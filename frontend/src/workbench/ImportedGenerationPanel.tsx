import type { ImportedGeneration } from './importGeneration'
import './ImportedGenerationPanel.css'

export default function ImportedGenerationPanel({ record, onClose, onLayoutChange }: { record: ImportedGeneration; onClose: () => void; onLayoutChange: () => void }) {
  const { response } = record
  const model = response.suggestion?.provenance.model || response.model || 'Not supplied'
  const usage = response.usage || response.suggestion?.usage
  return <section className="imported-generation" aria-label="Imported generation record">
    <details open={!record.applied} onToggle={() => { if (record.applied) requestAnimationFrame(onLayoutChange) }}>
      <summary>Imported generation · {record.applied ? 'Applied to canvas' : 'Not applied — current canvas kept'}</summary>
      <dl>
        <dt>Requirement</dt><dd className="imported-requirement">{response.query}</dd>
        <dt>Model (reported)</dt><dd>{model}</dd>
        <dt>Server-reported validation</dt><dd>{response.validation_status || 'not_run'}</dd>
        <dt>Result</dt><dd>{response.status}{response.error_code ? ` · ${response.error_code}` : ''}</dd>
        <dt>Tokens · input / output / total</dt><dd>{usage?.prompt_tokens ?? 'not supplied'} / {usage?.completion_tokens ?? 'not supplied'} / {usage?.total_tokens ?? 'not supplied'}</dd>
        <dt>Server time</dt><dd>{usage?.latency_ms != null ? `${usage.latency_ms} ms` : 'Not supplied'}</dd>
        <dt>Source file</dt><dd>{record.filename}</dd>
        <dt>File SHA256</dt><dd>{record.checksum}</dd>
      </dl>
      <p>Experimental result. Server validation and local BPMN import do not prove business correctness. Review activities, conditions and control flow. Model identity has not been independently verified on this computer.</p>
    </details>
    <button type="button" onClick={onClose} aria-label="Dismiss imported generation record">×</button>
  </section>
}
