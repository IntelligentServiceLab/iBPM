import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import AuthShell from './AuthShell'
import AccountMenu from './AccountMenu'
import { AccountContext } from './context'
import { isSessionActive, resetSession } from './transport'

afterEach(() => { resetSession(); vi.unstubAllGlobals(); vi.restoreAllMocks() })
const reply = (status: number, value: object) => ({ ok: status < 300, status, json: async () => value })

it('shows successful registration as a status on the sign-in form', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(reply(401, {})).mockResolvedValueOnce(reply(201, {})))
  render(<AuthShell><p>Private workspace</p></AuthShell>)
  fireEvent.click(await screen.findByRole('button', { name: /create an account/i }))
  fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'alice' } })
  fireEvent.change(screen.getByLabelText('Password', { exact: true }), { target: { value: 'Example123' } })
  fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'Example123' } })
  fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Account created. Please sign in.')
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

it('shows the login error without surfacing registration length rules', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(reply(401, {}))
    .mockResolvedValueOnce(reply(400, { detail: 'Incorrect username or password.' }))
  vi.stubGlobal('fetch', fetch)
  render(<AuthShell><p>Private workspace</p></AuthShell>)
  fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'alice' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'short' } })
  fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Incorrect username or password.')
  expect(fetch).toHaveBeenCalledTimes(2)
})

it('shows a styled inline error and focuses a short registration password', async () => {
  const fetch = vi.fn().mockResolvedValue(reply(401, {}))
  vi.stubGlobal('fetch', fetch)
  render(<AuthShell><p>Private workspace</p></AuthShell>)
  fireEvent.click(await screen.findByRole('button', { name: /create an account/i }))
  fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'alice' } })
  const password = screen.getByLabelText('Password', { exact: true })
  fireEvent.change(password, { target: { value: 'short' } })
  fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
  expect(screen.getByRole('alert')).toHaveClass('account-field-error')
  expect(password).toHaveFocus()
  expect(password).toHaveAccessibleDescription('Use 8–12 characters.')
  expect(fetch).toHaveBeenCalledTimes(1)
})

it('logs in with a cookie session and clears mounted content on expiry', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(reply(401, {})).mockResolvedValueOnce(reply(200,
    { user: { user_id: 'a', username: 'alice' }, csrf_token: 'session-csrf' }))
  vi.stubGlobal('fetch', fetch)
  const storage = vi.spyOn(Storage.prototype, 'setItem')
  render(<AuthShell><p>Private workspace</p></AuthShell>)
  fireEvent.change(await screen.findByLabelText('Username'), { target: { value: 'alice' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'long-password-123' } })
  fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
  expect(await screen.findByText('Private workspace')).toBeVisible()
  expect(isSessionActive()).toBe(true)
  expect(fetch.mock.calls[1][1].credentials).toBe('include')
  expect(storage).not.toHaveBeenCalled()
  act(() => { window.dispatchEvent(new Event('flowseek-session-expired')) })
  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeVisible()
  expect(screen.queryByText('Private workspace')).not.toBeInTheDocument()
})

it('refreshes the same cookie session before logout when in-memory verification was lost', async () => {
  const user = { user_id: 'a', username: 'alice' }
  const fetch = vi.fn().mockResolvedValueOnce(reply(200, { user, csrf_token: 'old-csrf' }))
    .mockResolvedValueOnce(reply(200, { user, csrf_token: 'fresh-csrf' }))
    .mockResolvedValueOnce(reply(200, { status: 'logged_out' }))
  vi.stubGlobal('fetch', fetch)
  render(<AuthShell><p>Private workspace</p><AccountMenu /></AuthShell>)
  await screen.findByText('Private workspace')
  resetSession()
  fireEvent.click(screen.getByRole('button', { name: 'User account' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Sign out' }))
  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeVisible()
  expect(fetch.mock.calls[1][0]).toContain('/v1/auth/session')
  expect(fetch.mock.calls[2][0]).toContain('/v1/auth/logout')
  expect(fetch.mock.calls[2][1].headers).toEqual({ 'X-CSRF-Token': 'fresh-csrf' })
  expect(fetch.mock.calls[2][1].credentials).toBe('include')
  expect(isSessionActive()).toBe(false)
  expect(screen.queryByText('Private workspace')).not.toBeInTheDocument()
})

it('does not revoke another account when the cookie session changed', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(reply(200, { user: { user_id: 'a', username: 'alice' }, csrf_token: 'a' }))
    .mockResolvedValueOnce(reply(200, { user: { user_id: 'b', username: 'bob' }, csrf_token: 'b' }))
  vi.stubGlobal('fetch', fetch)
  render(<AuthShell><p>Private workspace</p><AccountMenu /></AuthShell>)
  await screen.findByText('Private workspace')
  fireEvent.click(screen.getByRole('button', { name: 'User account' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Sign out' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Your account session changed.')
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(screen.getByText('Private workspace')).toBeVisible()
})

it('preserves the workspace and explains an origin rejection', async () => {
  const session = { user: { user_id: 'a', username: 'alice' }, csrf_token: 'csrf' }
  const fetch = vi.fn().mockResolvedValueOnce(reply(200, session)).mockResolvedValueOnce(reply(200, session))
    .mockResolvedValueOnce(reply(403, { detail: 'This request origin is not allowed.' }))
  vi.stubGlobal('fetch', fetch)
  render(<AuthShell><p>Private workspace</p><AccountMenu /></AuthShell>)
  await screen.findByText('Private workspace')
  fireEvent.click(screen.getByRole('button', { name: 'User account' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Sign out' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('this page address is not allowed')
  expect(screen.getByText('Private workspace')).toBeVisible()
  expect(isSessionActive()).toBe(true)
})

it('clears an expired session without issuing another logout request', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(reply(200, { user: { user_id: 'a', username: 'alice' }, csrf_token: 'csrf' }))
    .mockResolvedValueOnce(reply(401, {}))
  vi.stubGlobal('fetch', fetch)
  render(<AuthShell><p>Private workspace</p><AccountMenu /></AuthShell>)
  await screen.findByText('Private workspace')
  fireEvent.click(screen.getByRole('button', { name: 'User account' }))
  fireEvent.click(screen.getByRole('menuitem', { name: 'Sign out' }))
  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeVisible()
  expect(fetch).toHaveBeenCalledTimes(2)
})

it('checks registration confirmation without sending mismatched passwords', async () => {
  const fetch = vi.fn().mockResolvedValue(reply(401, {}))
  vi.stubGlobal('fetch', fetch)
  render(<AuthShell><p>Private</p></AuthShell>)
  fireEvent.click(await screen.findByRole('button', { name: 'New to iBPM? Create an account' }))
  fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'alice' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'Account123' } })
  fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'Different1' } })
  fireEvent.click(screen.getByRole('button', { name: 'Create account' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Passwords do not match.')
  expect(fetch).toHaveBeenCalledTimes(1)
})

it('shows only the requested avatar menu and supports escape and logout', async () => {
  const logout = vi.fn().mockResolvedValue(undefined)
  render(<AccountContext.Provider value={{ user: { user_id:'a', username:'alice' }, logout }}><AccountMenu /></AccountContext.Provider>)
  fireEvent.click(screen.getByRole('button', { name: 'User account' }))
  expect(screen.getByText('alice')).toBeVisible()
  expect(screen.getByRole('menuitem', { name:'My process library' })).toHaveAttribute('href','#/library')
  fireEvent.keyDown(document,{key:'Escape'})
  expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'User account' }))
  fireEvent.click(screen.getByRole('menuitem', { name:'Sign out' }))
  await waitFor(() => expect(logout).toHaveBeenCalledOnce())
})

it('opens account details when the pointer enters the compact chevron', () => {
  render(<AccountContext.Provider value={{ user: { user_id:'a', username:'alice' }, logout:vi.fn() }}><AccountMenu /></AccountContext.Provider>)
  const button = screen.getByRole('button', { name: 'User account' })
  fireEvent.pointerEnter(button.querySelector('.account-chevron-target')!, { pointerType:'mouse' })
  expect(screen.getByRole('menu', { name:'Account menu' })).toBeVisible()
  expect(button).toHaveAttribute('aria-expanded','true')
  expect(screen.getByText('alice')).toBeVisible()
  fireEvent.keyDown(document, { key:'Escape' })
  expect(button).toHaveAttribute('aria-expanded','false')
})

it('does not steal focus when Escape dismisses another control', () => {
  render(<AccountContext.Provider value={{ user: { user_id:'a', username:'alice' }, logout:vi.fn() }}><input aria-label="Other control" /><AccountMenu /></AccountContext.Provider>)
  const input = screen.getByRole('textbox', { name:'Other control' })
  input.focus()
  fireEvent.keyDown(input, { key:'Escape' })
  expect(input).toHaveFocus()
})
