import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { ProgressBar } from './components/bits'
import { LampSwitch } from './components/LampSwitch'
import { Approvals } from './components/Approvals'
import { Notices } from './components/Notices'
import { SessionStrip } from './components/SessionStrip'
import { Login } from './pages/Login'
import { Notifications } from './pages/Notifications'
import { Status } from './pages/Status'
import { browserName } from './push'
import { elapsed } from './time'

vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  useParams: () => ({ address: 'acme' }),
}))

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

function show(ui: React.ReactNode, answer: (path: string, init: RequestInit) => Response) {
  const calls = vi.fn(async (path: string, init: RequestInit) => answer(path, init))
  vi.stubGlobal('fetch', calls)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>)
  return calls
}

test('elapsed time', () => {
  const start = '2026-12-25T10:00:00Z'
  const after = (minutes: number) => elapsed(start, Date.parse(start) + minutes * 60_000)
  expect([-1, 0, 5, 60, 130, 1440, 4400].map(after)).toEqual([
    'just now',
    'just now',
    '5 min',
    '1 h',
    '2 h 10 min',
    '1 day',
    '3 days',
  ])
})

test('the strip says each state in words', async () => {
  const now = new Date().toISOString()
  const base = { host: 'pc', state_since: now, last_seen_at: now }
  show(<SessionStrip />, () =>
    json([
      { ...base, session_id: 'a', project: 'api', state: 'attention' },
      { ...base, session_id: 'b', project: 'web', state: 'working' },
    ]),
  )
  expect(await screen.findByText('Needs you')).toBeTruthy()
  expect(screen.getByText('Working')).toBeTruthy()
})

test('the switch asks for the opposite and shows the answer', async () => {
  const calls = show(<LampSwitch />, (_, init) =>
    json({ enabled: init.method !== 'PUT', connected: true, showing: null, state: 'working' }),
  )
  const button = await screen.findByRole('switch', { name: 'Lamp notifications' })
  expect(button.getAttribute('aria-checked')).toBe('true')
  fireEvent.click(button)
  expect(await screen.findByText(/^Off\./)).toBeTruthy()
  expect(screen.getByText('Now: Working')).toBeTruthy() // the board shows it without the lamp
  expect(calls.mock.calls.find(([, init]) => init.method === 'PUT')?.[1].body).toBe(
    '{"enabled":false}',
  )
})

test('a failed change is shown and the switch keeps its real position', async () => {
  show(<LampSwitch />, (_, init) =>
    init.method === 'PUT'
      ? json({ detail: 'Only an admin can do this' }, 403)
      : json({ enabled: true, connected: true, showing: 'done', state: 'done' }),
  )
  fireEvent.click(await screen.findByRole('switch'))
  expect((await screen.findByRole('alert')).textContent).toBe('Only an admin can do this')
  expect(screen.getByRole('switch').getAttribute('aria-checked')).toBe('true')
})

test('the status page asks only for the state, and says when there is no page', async () => {
  const calls = show(<Status />, () => json({ org: 'Acme', state: 'approval' }))
  expect((await screen.findByRole('status')).textContent).toBe('Approval waiting')
  expect(document.title).toBe('Approval waiting - Acme')
  expect(calls.mock.calls.map(([path]) => path)).toEqual(['/api/status/acme'])
  cleanup()
  show(<Status />, () => json({ detail: 'There is no status page at this address.' }, 404))
  expect((await screen.findByRole('alert')).textContent).toContain('no status page')
})

test('a progress bar says its numbers in words', () => {
  render(
    <ProgressBar label="Web" progress={{ total: 4, done: 1, late: 2, next_due: '2030-01-04' }} />,
  )
  expect(screen.getByRole('progressbar', { name: 'Web: 1 of 4 done' })).toBeTruthy()
  expect(screen.getByText('2 late')).toBeTruthy()
  expect(screen.getByText(/^next: .*4.*2030/)).toBeTruthy() // the 4th in every timezone
})

test('a notice links to its app, and dismissing it asks the board', async () => {
  const notice = {
    id: 7,
    source: 'billing',
    kind: 'approval',
    title: 'Deploy 3.44.0?',
    link: 'https://tm.example/approvals/1',
    urgent: true,
    opened_at: new Date().toISOString(),
  }
  let open = true
  show(<Notices />, (path) => {
    if (path === '/api/notices/7/dismiss') {
      open = false
      return new Response(null, { status: 204 })
    }
    return json(open ? [notice] : [])
  })
  const link = await screen.findByRole('link', { name: 'Deploy 3.44.0?' })
  expect(link.getAttribute('href')).toBe(notice.link)
  expect(screen.getByText(/Approval waiting/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss Deploy 3.44.0?' }))
  await waitFor(() => expect(screen.queryByText('Waiting for you')).toBeNull())
})

test('a code approves only the requests that were on screen', async () => {
  const first = { id: 1, text: 'Rename Acme to Big', asked_by: 'laptop' }
  let list = [first]
  const sent: unknown[] = []
  show(<Approvals />, (path, init) => {
    if (path !== '/api/approvals/approve') return json(list)
    sent.push(JSON.parse(String(init.body)))
    return json({ detail: 'This code is wrong' }, 422)
  })
  const field = await screen.findByLabelText('Code from your authenticator app')
  fireEvent.input(field, { target: { value: '123456' } })
  list = [first, { id: 2, text: 'Delete Acme', asked_by: 'laptop' }]
  await new Promise((later) => setTimeout(later, 3_500)) // the list is asked for again meanwhile
  expect(screen.queryByText('Delete Acme')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }))
  expect((await screen.findByRole('alert')).textContent).toBe('This code is wrong')
  expect(sent).toEqual([{ ids: [1], code: '123456' }])
  expect(await screen.findByRole('button', { name: 'Approve all 2' })).toBeTruthy()
}, 10_000)

test('notification choices are saved as shown', async () => {
  const calls = show(<Notifications />, (_, init) =>
    init.method === 'PUT'
      ? new Response(null, { status: 204 })
      : json({
          email: null,
          email_ready: true,
          email_events: ['approval'],
          push_key: null,
          push_events: ['session'],
          devices: [],
        }),
  )
  fireEvent.click(await screen.findByLabelText('An alert, by email'))
  fireEvent.click(screen.getByLabelText('Claude has waited a minute for you, by push'))
  fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'ada@example.com' } })
  fireEvent.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Saved')).toBeTruthy()
  const sent = calls.mock.calls.find(([, init]) => init.method === 'PUT')?.[1].body
  expect(JSON.parse(String(sent))).toEqual({
    email: 'ada@example.com',
    email_events: ['approval', 'alert'],
    push_events: [],
  })
  expect(screen.getByText('Push is not set up on this server yet.')).toBeTruthy()
})

test('browsers get names a person recognises', () => {
  const chrome =
    'Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 Chrome/143.0 Mobile Safari/537.36'
  const safari = 'Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) Version/26.1 Safari/604.1'
  expect([chrome, safari, 'curl'].map(browserName)).toEqual([
    'Chrome on Android',
    'Safari on iPhone',
    'Browser',
  ])
})

test('sign-in asks for the code second and sends everything together', async () => {
  const bodies: unknown[] = []
  show(<Login />, (_, init) => {
    bodies.push(JSON.parse(String(init.body)))
    return bodies.length === 1
      ? json({ next: 'code' })
      : json({ detail: 'This code is wrong' }, 401)
  })
  fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'ada' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'pw' } })
  fireEvent.click(screen.getByRole('button', { name: 'Next' }))
  fireEvent.change(await screen.findByLabelText('Code from your authenticator app'), {
    target: { value: '123456' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
  expect((await screen.findByRole('alert')).textContent).toBe('This code is wrong')
  expect(bodies).toEqual([
    { username: 'ada', password: 'pw', code: '' },
    { username: 'ada', password: 'pw', code: '123456' },
  ])
})
