import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { authHeaders, resetSession, setSession } from './transport'
import { AccountContext, type User } from './context'
import './auth.css'

const base = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')

export default function AuthShell({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [legacy, setLegacy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [register, setRegister] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const [fieldError, setFieldError] = useState<{ field: string; message: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const channel = useRef<BroadcastChannel | null>(null)

  useEffect(() => {
    let live = true
    const expired = () => { resetSession(); setUser(null); setPassword(''); setConfirm(''); window.location.hash = '#/login' }
    window.addEventListener('flowseek-session-expired', expired)
    if (typeof BroadcastChannel !== 'undefined') {
      channel.current = new BroadcastChannel('flowseek-auth')
      channel.current.onmessage = () => { resetSession(); window.location.reload() }
    }
    fetch(`${base}/v1/auth/session`, { credentials: 'include' }).then(async response => {
      const payload = await response.json()
      if (!live) return
      if (response.ok && payload.mode === 'legacy_local') { setLegacy(true); return }
      if (response.ok && payload.user) { setSession(payload.csrf_token); setUser(payload.user) }
      else { resetSession(); if (response.status !== 401) setError(payload.detail || 'The account service is unavailable.') }
    }).catch(() => { if (live) setError('Cannot connect to the account service. Check that the backend is running.') }).finally(() => { if (live) setLoading(false) })
    return () => { live = false; window.removeEventListener('flowseek-session-expired', expired); channel.current?.close() }
  }, [])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(''); setSuccess('')
    const passwordLength = Array.from(password).length
    const issue = !/^[A-Za-z0-9_]{3,32}$/.test(username)
      ? { field: 'account-username', message: username ? 'Use 3–32 letters, numbers or underscores.' : 'Enter your username.' }
      : !password || (register && (passwordLength < 8 || passwordLength > 12))
        ? { field: 'account-password', message: password ? 'Use 8–12 characters.' : 'Enter your password.' }
        : register && password !== confirm
          ? { field: 'account-confirm', message: confirm ? 'Passwords do not match.' : 'Confirm your password.' }
          : null
    setFieldError(issue)
    if (issue) {
      event.currentTarget.querySelector<HTMLInputElement>(`#${issue.field}`)?.focus()
      return
    }
    setBusy(true)
    try {
      const response = await fetch(`${base}/v1/auth/${register ? 'register' : 'login'}`, {
        method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password, ...(register ? { confirm_password: confirm } : {}) }),
      })
      const payload = await response.json()
      if (!response.ok) throw new Error(typeof payload.detail === 'string' ? payload.detail : 'The account request could not be completed.')
      if (register) { setRegister(false); setSuccess('Account created. Please sign in.'); setPassword(''); setConfirm('') }
      else { resetSession(); setSession(payload.csrf_token); setUser(payload.user); setPassword(''); channel.current?.postMessage('changed'); window.location.hash = '#/workspace' }
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'The request failed. Try again.') }
    finally { setBusy(false) }
  }
  async function logout() {
    let response: Response
    try {
      // Re-read the cookie-backed session: hot reload can reset the in-memory CSRF value.
      const current = await fetch(`${base}/v1/auth/session`, { credentials: 'include' })
      if (current.status === 401) response = current
      else {
        if (!current.ok) throw new Error('The account service is unavailable. Try signing out again when it is running.')
        const session = await current.json()
        if (session.user?.user_id !== user?.user_id) {
          throw new Error('Your account session changed. Refresh the page before signing out.')
        }
        if (typeof session.csrf_token !== 'string' || !session.csrf_token) {
          throw new Error('Could not verify your session. Refresh the page and try again.')
        }
        setSession(session.csrf_token)
        response = await fetch(`${base}/v1/auth/logout`, { method: 'POST', credentials: 'include', headers: authHeaders('POST') })
      }
    } catch (error) {
      if (error instanceof TypeError) throw new Error('Cannot reach the account service. Check that the backend is running.')
      throw error
    }
    if (!response.ok && response.status !== 401) {
      const payload = await response.json().catch(() => ({}))
      if (response.status === 403 && payload.detail === 'This request origin is not allowed.') {
        throw new Error('Sign out was blocked because this page address is not allowed by the backend.')
      }
      if (response.status === 403) throw new Error('Could not verify sign out. Refresh the page and try again.')
      throw new Error('The account service could not complete sign out. Please try again.')
    }
    resetSession(); setUser(null); setError(''); channel.current?.postMessage('changed'); window.location.hash = '#/login'
  }

  if (loading) return <main className="account-screen"><p role="status">Restoring your session…</p></main>
  if (legacy) return <>{children}</>
  if (user) return <AccountContext.Provider key={user.user_id} value={{ user, logout }}>{children}</AccountContext.Provider>
  const fieldState = (field: string, help?: string) => ({
    'aria-invalid': fieldError?.field === field || undefined,
    'aria-describedby': [help, fieldError?.field === field ? 'account-field-error' : null].filter(Boolean).join(' ') || undefined,
  })
  const feedback = (field: string) => fieldError?.field === field &&
    <p id="account-field-error" className="account-field-error" role="alert">{fieldError.message}</p>
  return <main className="account-screen"><section className="account-card">
    <div className="account-brand"><img className="brand-logo" src="/branding/ibpm-logo.png" alt="iBPM" /></div>
    <h1>{register ? 'Create account' : 'Sign in to iBPM'}</h1><p>Find processes. Make them your own.</p>
    <form onSubmit={submit} noValidate>
      <label htmlFor="account-username">Username</label><input id="account-username" autoComplete="username" required value={username} onChange={e => { setUsername(e.target.value); if (fieldError?.field === e.target.id) setFieldError(null) }} {...fieldState('account-username')} />
      {feedback('account-username')}
      <label htmlFor="account-password">Password</label><input id="account-password" type="password" autoComplete={register ? 'new-password' : 'current-password'} required value={password} onChange={e => { setPassword(e.target.value); if (fieldError?.field === e.target.id) setFieldError(null) }} {...fieldState('account-password', register && fieldError?.field !== 'account-password' ? 'account-password-help' : undefined)} />
      {register && fieldError?.field !== 'account-password' && <p id="account-password-help" className="account-field-help">Use 8–12 characters.</p>}
      {feedback('account-password')}
      {register && <><label htmlFor="account-confirm">Confirm password</label><input id="account-confirm" type="password" autoComplete="new-password" required value={confirm} onChange={e => { setConfirm(e.target.value); if (fieldError?.field === e.target.id) setFieldError(null) }} {...fieldState('account-confirm')} />{feedback('account-confirm')}</>}
      {success && <p role="status" className="account-success">{success}</p>}
      {error && <p role="alert" className="account-error">{error}</p>}
      <button className="account-primary" disabled={busy}>{busy ? 'Please wait…' : register ? 'Create account' : 'Sign in'}</button>
    </form>
    <button className="account-switch" onClick={() => { setRegister(!register); setError(''); setSuccess(''); setFieldError(null); setPassword(''); setConfirm('') }}>{register ? 'Already have an account? Sign in' : 'New to iBPM? Create an account'}</button>
  </section></main>
}
