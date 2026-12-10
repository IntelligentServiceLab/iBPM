import { useEffect, useRef } from 'react'

interface ReviewDialogProps {
  title: string
  description: string
  editSummary: string
  content: string
  representationLabel: string
  sourceProcessId: string
  validationError: string
  submitting: boolean
  onTitleChange: (value: string) => void
  onDescriptionChange: (value: string) => void
  onEditSummaryChange: (value: string) => void
  onCancel: () => void
  onConfirm: () => void
}

export default function ReviewDialog(props: ReviewDialogProps) {
  const { title, description, editSummary, content, representationLabel, sourceProcessId, validationError, submitting, onTitleChange, onDescriptionChange, onEditSummaryChange, onCancel, onConfirm } = props
  const titleRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    titleRef.current?.focus()
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !submitting) onCancel()
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [onCancel, submitting])

  return <div className="modal-backdrop"><section className="review-dialog" role="dialog" aria-modal="true" aria-labelledby="review-title" aria-describedby="review-copy">
    <div className="dialog-heading"><div><span className="panel-kicker">Review before publishing</span><h2 id="review-title">Submit for review</h2></div><button className="icon-button" type="button" onClick={onCancel} aria-label="Close" disabled={submitting}>×</button></div>
    <p className="dialog-copy" id="review-copy">A new version is published after approval. Check the name, description, change summary and process structure.</p>
    <div className="review-summary"><span>Source: {sourceProcessId}</span><span>{validationError ? 'Structure needs attention' : 'Structure validated'}</span></div>
    <details className="xml-preview"><summary>Review {representationLabel} ({content.length} characters)</summary><pre>{content}</pre></details>
    <label className="field-label" htmlFor="review-process-title">Process name</label><input ref={titleRef} id="review-process-title" className="dialog-input" value={title} onChange={(event) => onTitleChange(event.target.value)} />
    <label className="field-label" htmlFor="review-description">Description</label><textarea id="review-description" className="dialog-input" value={description} onChange={(event) => onDescriptionChange(event.target.value)} rows={3} />
    <label className="field-label" htmlFor="review-summary">Change summary (optional)</label><textarea id="review-summary" className="dialog-input" value={editSummary} onChange={(event) => onEditSummaryChange(event.target.value)} rows={2} />
    {validationError && <div className="panel-error" role="alert">{validationError}</div>}
    <div className="dialog-actions"><button className="secondary-button" type="button" onClick={onCancel} disabled={submitting}>Cancel</button><button className="primary-button" type="button" onClick={onConfirm} disabled={submitting}>{submitting ? 'Submitting…' : 'Submit for review'}</button></div>
  </section></div>
}
