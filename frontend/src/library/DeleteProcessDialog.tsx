import { useEffect, useId, useRef } from 'react'

export default function DeleteProcessDialog({ title, busy, error, onCancel, onConfirm }: {
  title: string; busy: boolean; error: string; onCancel(): void; onConfirm(): void
}) {
  return <ProcessConfirmation heading="Delete process?" message="This process will be removed from your library and recommendations."
    confirmLabel="Delete" cancelLabel="Cancel" title={title} busy={busy} error={error} onCancel={onCancel} onConfirm={onConfirm} />
}

export function ProcessConfirmation({ heading, message, confirmLabel, cancelLabel, title, busy = false, error, onCancel, onConfirm }: {
  heading: string; message: string; confirmLabel: string; cancelLabel: string; title?: string;
  busy?: boolean; error?: string; onCancel(): void; onConfirm(): void
}) {
  const id = useId()
  const root = useRef<HTMLElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    cancel.current?.focus()
    return () => { if (previous?.isConnected) previous.focus() }
  }, [])
  return <div className="library-delete-overlay" onMouseDown={event => {
    if (event.target === event.currentTarget && !busy) onCancel()
  }}>
    <section ref={root} className="library-delete-dialog" role="alertdialog" aria-modal="true"
      aria-labelledby={`${id}-title`} aria-describedby={`${id}-copy`} aria-busy={busy}
      onKeyDown={event => {
        if (event.key === 'Escape') { event.preventDefault(); if (!busy) onCancel() }
        if (event.key === 'Tab') {
          const buttons = root.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')
          if (!buttons?.length) { event.preventDefault(); return }
          if (event.shiftKey && document.activeElement === buttons[0]) { event.preventDefault(); buttons[buttons.length - 1].focus() }
          else if (!event.shiftKey && document.activeElement === buttons[buttons.length - 1]) { event.preventDefault(); buttons[0].focus() }
        }
      }}>
      <h2 id={`${id}-title`}>{heading}</h2>
      <p id={`${id}-copy`}>{message}</p>
      {title && <div className="library-delete-name">{title}</div>}
      {error && <p className="library-error" role="alert">{error}</p>}
      <div className="library-delete-actions">
        <button ref={cancel} type="button" className="secondary-button" disabled={busy} onClick={onCancel}>{cancelLabel}</button>
        <button type="button" className="secondary-button library-confirm-delete" disabled={busy} onClick={onConfirm}>{busy ? 'Deleting…' : confirmLabel}</button>
      </div>
    </section>
  </div>
}
