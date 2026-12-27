import * as React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { OrgStatus } from './components/OrgStatus'
import { Join } from './pages/Join'
import { Org } from './pages/Org'

const navigate = vi.fn()
vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children }: { to: string; children: React.ReactNode }) => (
    <a href={to}>{children}</a>
  ),
  getRouteApi: () => ({ useParams: () => ({ id: '7' }) }),
  useNavigate: () => navigate,
  useParams: () => ({ id: '7' }),
}))

beforeEach(() => navigate.mockReset())
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  location.hash = ''
})

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

function show(ui: React.ReactNode, answers: Record<string, () => Response>) {
  const calls = vi.fn(async (path: string, init: RequestInit) => {
    const answer = answers[`${init.method} ${path}`]
    return answer ? answer() : json({ detail: `unexpected ${init.method} ${path}` }, 500)
  })
  vi.stubGlobal('fetch', calls)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <React.Suspense>{ui}</React.Suspense>
    </QueryClientProvider>,
  )
  return calls
}

const ada = { username: 'ada', name: 'Ada', is_admin: false, mfa_ready: true }
const invite = { org: 'Acme', role: 'write', invited_by: 'Bob' }

test('someone signed in joins with one click', async () => {
  location.hash = '#secret'
  const calls = show(<Join />, {
    'POST /api/invites/look': () => json(invite),
    'GET /api/me': () => json(ada),
    'POST /api/invites/accept': () => json({ id: 7 }),
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Join Acme' }))
  await vi.waitFor(() =>
    expect(navigate).toHaveBeenCalledWith({ to: '/orgs/$id', params: { id: '7' } }),
  )
  expect(calls.mock.calls.every(([path]) => !path.includes('secret'))).toBe(true)
})

test('someone new makes an account', async () => {
  location.hash = '#secret'
  const calls = show(<Join />, {
    'POST /api/invites/look': () => json(invite),
    'GET /api/me': () => json({ detail: 'Sign in first' }, 401),
    'POST /api/invites/sign-up': () => new Response(null, { status: 204 }),
  })
  const type = async (label: string | RegExp, value: string) =>
    fireEvent.change(await screen.findByLabelText(label), { target: { value } })
  await type('Your name', 'Cleo')
  await type('Username', 'cleo')
  await type(/^Password/, 'a long password')
  fireEvent.click(screen.getByRole('button', { name: /^Next/ }))
  await vi.waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/setup' }))
  const sent = calls.mock.calls.find(([path]) => path.endsWith('sign-up'))?.[1].body
  expect(JSON.parse(String(sent))).toEqual({
    token: 'secret',
    name: 'Cleo',
    username: 'cleo',
    password: 'a long password',
  })
})

test('only admins can invite and change people', async () => {
  const page = (role: string) => ({
    'GET /api/me': () => json(ada),
    'GET /api/orgs': () => json([]),
    'GET /api/orgs/7': () =>
      json({
        id: 7,
        name: 'Acme',
        role,
        members: [
          { username: 'ada', name: 'Ada', role },
          { username: 'bob', name: 'Bob', role: 'admin' },
        ],
        invites: [],
      }),
    'GET /api/orgs/7/status': () =>
      json({
        allowed: true,
        address: null,
        state: 'working',
        sources: [
          { kind: 'folder', name: 'api', org_id: 7, org: 'Acme' },
          { kind: 'app', name: 'monitoring', org_id: 8, org: 'Other' },
        ],
      }),
    'PUT /api/orgs/7/status/source': () => new Response(null, { status: 204 }),
    'PUT /api/orgs/7/status/page': () => new Response(null, { status: 204 }),
    'POST /api/orgs/7/invites': () => json({ token: 'secret' }, 201),
  })
  show(<Org />, page('read'))
  await screen.findByText('Can look')
  expect(screen.queryByRole('button', { name: 'Remove Bob' })).toBeNull()
  expect(screen.queryByText('Invite someone')).toBeNull()
  cleanup()

  show(<Org />, page('admin'))
  expect(await screen.findByRole('button', { name: 'Remove Bob' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Make an invite link' }))
  expect(await screen.findByText(`${location.origin}/join#secret`)).toBeTruthy()
})

test('the status section: what counts, and the page', async () => {
  const org = { id: 7, name: 'Acme & Sons', role: 'admin' as const, members: [], invites: [] }
  const calls = show(<OrgStatus org={org} />, {
    'GET /api/orgs/7/status': () =>
      json({
        allowed: true,
        address: null,
        state: 'working',
        sources: [
          { kind: 'folder', name: 'api', org_id: 7, org: 'Acme & Sons' },
          { kind: 'app', name: 'monitoring', org_id: 8, org: 'Other' },
        ],
      }),
    'PUT /api/orgs/7/status/source': () => new Response(null, { status: 204 }),
    'PUT /api/orgs/7/status/page': () => new Response(null, { status: 204 }),
  })
  const sent = (path: string) =>
    calls.mock.calls.filter(([to]) => to === path).map(([, init]) => JSON.parse(String(init.body)))
  expect(await screen.findByText('Now: Working')).toBeTruthy()
  expect(screen.getByRole<HTMLInputElement>('checkbox', { name: /^api/ }).checked).toBe(true)
  fireEvent.click(screen.getByRole('checkbox', { name: /^monitoring.*counts for Other/ }))
  await vi.waitFor(() =>
    expect(sent('/api/orgs/7/status/source')).toEqual([
      { kind: 'app', name: 'monitoring', counts: true },
    ]),
  )
  fireEvent.click(screen.getByRole('button', { name: 'Turn on' }))
  await vi.waitFor(() =>
    expect(sent('/api/orgs/7/status/page')).toEqual([{ address: 'acme-sons' }]),
  )
})
