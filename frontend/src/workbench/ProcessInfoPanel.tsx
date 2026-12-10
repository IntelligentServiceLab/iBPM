import type { ProcessModelDetail } from './types'

export default function ProcessInfoPanel({ artifact }: { artifact: ProcessModelDetail }) {
  return <aside className="tool-rail process-info" aria-label="Process information">
    <div className="panel-heading"><div><span className="panel-kicker">SOURCE ARTIFACT</span><h2>Process Information</h2></div><span className="panel-badge">Read only</span></div>
    <p className="panel-help">Conversion was not available, so the original DOT workflow is shown as a read-only Graphviz preview.</p>
    <dl className="artifact-details">
      <div><dt>Process ID</dt><dd>{artifact.process_id}</dd></div>
      <div><dt>Notation</dt><dd>Workflow graph</dd></div>
      <div><dt>Source format</dt><dd>DOT/GV</dd></div>
      <div><dt>Checksum</dt><dd title={artifact.checksum_sha256}>{artifact.checksum_sha256.slice(0, 12)}…</dd></div>
    </dl>
    <section className="process-legend"><h3>Legend</h3><p><i className="legend-start" /> Start / end</p><p><i className="legend-task" /> Business activity</p><p><i className="legend-gateway" /> AND / OR / XOR gateway</p><p><i className="legend-edge" /> Control flow</p></section>
    <p className="info-note">The .gv extension contains DOT text. It is the authoritative repository source and is never overwritten by canvas edits.</p>
  </aside>
}
