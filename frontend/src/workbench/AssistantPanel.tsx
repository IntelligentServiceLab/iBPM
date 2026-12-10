import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent as ReactKeyboardEvent } from 'react'
import AssistantRobotIcon from './AssistantRobotIcon'
import type {
  AssistantStrategy,
  ConversationPhase,
  DotToBpmnReport,
  SessionMessage,
} from './types'

interface AssistantPanelProps {
  messages: SessionMessage[]
  phase: ConversationPhase
  input: string
  mode: AssistantStrategy
  loading: boolean
  error: string
  conversion: DotToBpmnReport | null
  examples: Array<{ label: string; query: string }>
  onInputChange: (value: string) => void
  onModeChange: (mode: AssistantStrategy) => void
  onSubmit: (event: FormEvent<HTMLFormElement>) => void
  onExample: (value: string) => void
  onGenerate: (query: string) => void
}

export default function AssistantPanel({
  messages,
  phase,
  input,
  mode,
  loading,
  error,
  conversion,
  examples,
  onInputChange,
  onModeChange,
  onSubmit,
  onExample,
  onGenerate,
}: AssistantPanelProps) {
  const [modeOpen, setModeOpen] = useState(false)
  const modeMenuRef = useRef<HTMLDivElement>(null)
  const modeTriggerRef = useRef<HTMLButtonElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)

  useLayoutEffect(() => {
    const textarea = inputRef.current
    if (!textarea) return
    textarea.style.height = '0px'
    textarea.style.height = `${Math.min(textarea.scrollHeight, 96)}px`
  }, [input])

  useEffect(() => {
    if (!modeOpen) return

    const closeOutside = (event: PointerEvent) => {
      if (!modeMenuRef.current?.contains(event.target as Node)) setModeOpen(false)
    }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      setModeOpen(false)
      modeTriggerRef.current?.focus()
    }

    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.removeEventListener('pointerdown', closeOutside)
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [modeOpen])

  const handleInputKeyDown = (event: ReactKeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
    event.preventDefault()
    event.currentTarget.form?.requestSubmit()
  }

  return <aside className="assistant-panel" aria-label="Process assistant">
    <div className="assistant-heading">
      <div className="assistant-title-group">
        <AssistantRobotIcon />
        <h2>Process Assistant</h2>
      </div>
    </div>

    <div className="assistant-feed" aria-live="polite">
      {mode === 'generation_only' && <p className="generation-guidance">Generated diagrams are editable drafts. Review and refine the business logic.</p>}
      {messages.map((item) => <div className={`message ${item.role}`} key={item.id}>
        <span className="message-role">{item.role === 'user' ? 'You' : item.role === 'system' ? 'System' : 'iBPM'}</span>
        <div className="message-bubble">
          {item.content.split('\n\n').map((paragraph, index) => <p key={index}>{paragraph}</p>)}
          {item.generationQuery && <div className="result-summary-footer">
            <button type="button" onClick={() => onGenerate(item.generationQuery!)} disabled={loading}>Switch to Generate</button>
          </div>}
        </div>
      </div>)}
      {loading && <div className="searching-state"><span className="preview-spinner" />{mode === 'generation_only' || phase !== 'searching' ? 'Generating and validating your process. A structure correction may take a little longer…' : 'Searching for a matching process…'}</div>}
      {conversion && conversion.semantic_validation_status !== 'passed' && <ConversionQuality report={conversion} />}
    </div>

    {error && <div className="panel-error" role="alert">{error}</div>}
    <form className="assistant-composer" onSubmit={onSubmit}>
      <div className="mode-control">
        <span id="assistant-mode-label">Mode</span>
        <div className="mode-picker" ref={modeMenuRef}>
          <button
            className="mode-trigger"
            type="button"
            role="combobox"
            aria-labelledby="assistant-mode-label"
            aria-controls="assistant-mode-options"
            aria-expanded={modeOpen}
            aria-haspopup="listbox"
            disabled={loading}
            ref={modeTriggerRef}
            onClick={() => setModeOpen((open) => !open)}
          >
            <span><i aria-hidden="true" />{mode === 'recommendation_first' ? 'Recommendation' : 'Generation'}</span>
            <svg viewBox="0 0 12 8" aria-hidden="true"><path d="m1 1 5 5 5-5" /></svg>
          </button>
          {modeOpen && <div className="mode-menu" id="assistant-mode-options" role="listbox" aria-label="Mode options">
            <button type="button" role="option" aria-selected={mode === 'recommendation_first'} onClick={() => { onModeChange('recommendation_first'); setModeOpen(false) }}>
              <span className="mode-check" aria-hidden="true">{mode === 'recommendation_first' ? '✓' : ''}</span>
              <span>Recommendation</span>
            </button>
            <button type="button" role="option" aria-selected={mode === 'generation_only'} onClick={() => { onModeChange('generation_only'); setModeOpen(false) }}>
              <span className="mode-check" aria-hidden="true">{mode === 'generation_only' ? '✓' : ''}</span>
              <span>Generation</span>
            </button>
          </div>}
        </div>
      </div>
      <div className="composer-input-row">
        <textarea
          id="business-request"
          aria-label="Business process requirement"
          value={input}
          onChange={(event) => onInputChange(event.target.value)}
          onKeyDown={handleInputKeyDown}
          placeholder="Describe the process you need…"
          rows={2}
          ref={inputRef}
        />
        <button className="primary-button composer-send" type="submit" aria-label={loading ? 'Searching' : 'Send'} disabled={loading}>
          <span>{loading ? '…' : 'Send'}</span><i aria-hidden="true">→</i>
        </button>
      </div>
      <div className="example-queries" aria-label="Example requirements">
        {examples.map((example) => <button type="button" key={example.label} onClick={() => onExample(example.query)}>{example.label}</button>)}
      </div>
    </form>
  </aside>
}

function ConversionQuality({ report }: { report: DotToBpmnReport }) {
  const errors = report.diagnostics.filter((item) => item.severity === 'error')
  const warnings = report.diagnostics.filter((item) => item.severity === 'warning')
  const failed = report.semantic_validation_status === 'failed'
  const ordered = [...errors, ...warnings]
  const summary = errors.length > 0
    ? `Conversion quality · ${errors.length} error${errors.length === 1 ? '' : 's'}`
    : `Conversion quality · ${warnings.length} warning${warnings.length === 1 ? '' : 's'}`

  return <details className={`conversion-quality ${failed ? 'failed' : 'warning'}`}>
    <summary>{summary}</summary>
    <p>{failed
      ? 'The derived model did not pass structural or semantic validation. The original DOT remains available.'
      : 'The process was converted, but some source semantics require attention.'}</p>
    <ul>
      {ordered.map((item) => <li key={`${item.code}:${item.source_element_ids.join('|')}`}>
        <strong>{item.severity} · {item.code.replaceAll('_', ' ')}</strong>: {item.message}
      </li>)}
    </ul>
  </details>
}
