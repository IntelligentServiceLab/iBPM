import { cloneElement, useId, useState, type ReactElement } from 'react'
import './ControlHint.css'

export default function ControlHint({ text, children }: {
  text: string
  children: ReactElement<{ 'aria-describedby'?: string }>
}) {
  const id = useId()
  const [dismissed, setDismissed] = useState(false)
  return <span className="control-hint" data-dismissed={dismissed}
    onPointerEnter={() => setDismissed(false)} onFocusCapture={() => setDismissed(false)}
    onKeyDownCapture={event => { if (event.key === 'Escape') setDismissed(true) }}>
    {cloneElement(children, { 'aria-describedby': [children.props['aria-describedby'], id].filter(Boolean).join(' ') })}
    <span className="control-hint-copy" role="tooltip" id={id}>{text}</span>
  </span>
}
