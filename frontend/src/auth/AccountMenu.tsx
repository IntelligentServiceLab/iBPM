import { useEffect, useRef, useState } from 'react'
import { useAccount } from './context'
import ControlHint from '../workbench/ControlHint'

export default function AccountMenu() {
  const { user, logout } = useAccount()
  const [open, setOpen] = useState(false)
  const [error, setError] = useState('')
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const cancelClose = () => { if (closeTimer.current) clearTimeout(closeTimer.current) }
  useEffect(() => {
    const dismiss = (e: PointerEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false) }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape' && root.current?.querySelector('[role="menu"]')) { setOpen(false); trigger.current?.focus() } }
    document.addEventListener('pointerdown', dismiss); document.addEventListener('keydown', key)
    return () => { document.removeEventListener('pointerdown', dismiss); document.removeEventListener('keydown', key); if (closeTimer.current) clearTimeout(closeTimer.current) }
  }, [])
  if (!user) return null
  const icon = <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="3" /><path d="M5 21v-2a7 7 0 0 1 14 0v2" /></svg>
  return <div className="account-menu" ref={root} onPointerEnter={cancelClose}
    onPointerLeave={event => { if (event.pointerType !== 'touch') { cancelClose(); closeTimer.current = setTimeout(() => setOpen(false), 180) } }}
    onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false) }}>
    <ControlHint text="View your account, open your process library or sign out."><button ref={trigger} className="account-avatar" aria-label="User account" aria-expanded={open} aria-haspopup="menu" onClick={() => setOpen(!open)}>{icon}<span className="account-chevron-target" aria-hidden="true" onPointerEnter={event => { if (event.pointerType !== 'touch') { cancelClose(); setOpen(true) } }}><svg className="account-chevron" viewBox="0 0 16 16"><path d="m4 6 4 4 4-4" /></svg></span></button></ControlHint>
    {open && <div className="account-dropdown" role="menu" aria-label="Account menu">
      <div className="account-identity">{icon}<div><strong>{user.username}</strong><small>Signed in as</small></div></div>
      <a href="#/library" role="menuitem" onClick={() => setOpen(false)}>My process library</a>
      <button role="menuitem" onClick={() => { setError(''); void logout().catch(error => setError(error instanceof Error ? error.message : 'Could not sign out. Try again.')) }}>Sign out</button>
      {error && <p role="alert">{error}</p>}
    </div>}
  </div>
}
