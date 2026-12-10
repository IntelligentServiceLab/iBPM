// Runtime-only CSRF and cancellable requests. Login cookies are HttpOnly.
let csrf = ''
let authenticated = false
const pending = new Set<() => void>()
export const isSessionActive = () => authenticated
export function setSession(token: string) { csrf = token; authenticated = true }
export function authHeaders(method = 'GET'): Record<string, string> {
  return !['GET', 'HEAD'].includes(method.toUpperCase()) && csrf ? { 'X-CSRF-Token': csrf } : {}
}
export function trackRequest(abort: () => void) { pending.add(abort); return () => { pending.delete(abort) } }
export function resetSession() {
  authenticated = false; csrf = ''
  for (const abort of pending) abort()
  pending.clear()
}
export function checkSession(status: number) {
  if (status === 401 && authenticated) window.dispatchEvent(new Event('flowseek-session-expired'))
}
