import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { processStatusOptions as options } from './processStatus'

export default function StatusFilter({ value, onChange }: { value: string; onChange(value: string): void }) {
  const id = useId()
  const root = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const selected = Math.max(0, options.findIndex(option => option.value === value))
  const [active, setActive] = useState(selected)
  useEffect(() => {
    const dismiss = (event: PointerEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(false) }
    document.addEventListener('pointerdown', dismiss)
    return () => document.removeEventListener('pointerdown', dismiss)
  }, [])
  const choose = (index: number) => { onChange(options[index].value); setOpen(false) }
  const keys = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (event.key === 'Escape' || event.key === 'Tab') { setOpen(false); return }
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      if (open) choose(active)
      else { setActive(selected); setOpen(true) }
    } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault()
      setOpen(true)
      setActive(event.key === 'Home' ? 0 : event.key === 'End' ? options.length - 1
        : !open ? selected : (active + (event.key === 'ArrowDown' ? 1 : options.length - 1)) % options.length)
    }
  }
  return <div className="library-status-filter" ref={root} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false) }}>
    <button type="button" className="library-status-trigger" role="combobox" aria-label="Filter processes by status"
      aria-haspopup="listbox" aria-expanded={open} aria-controls={id} aria-activedescendant={open ? `${id}-${active}` : undefined}
      onKeyDown={keys} onClick={() => { setActive(selected); setOpen(!open) }}>
      {options[selected].label}<svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" /></svg>
    </button>
    {open && <div className="library-status-menu" role="listbox" id={id} aria-label="Process status">
      {options.map((option, index) => <button key={option.value} type="button" role="option" id={`${id}-${index}`}
        tabIndex={-1} aria-selected={selected === index} className={active === index ? 'is-highlighted' : ''}
        onPointerMove={() => setActive(index)} onMouseDown={event => event.preventDefault()} onClick={() => choose(index)}>
        {option.label}{selected === index && <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m3 8 3 3 7-7" /></svg>}
      </button>)}
    </div>}
  </div>
}
