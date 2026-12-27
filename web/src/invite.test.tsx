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
    'GET /api/orgs/7/status': () => json({ allowed: true, page: null }),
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

test('turning the status page on suggests an address', async () => {
  const org = { id: 7, name: 'Acme & Sons', role: 'admin' as const, members: [], invites: [] }
  const calls = show(<OrgStatus org={org} />, {
    'GET /api/orgs/7/status': () => json({ allowed: true, page: null }),
    'PUT /api/orgs/7/status': () => new Response(null, { status: 204 }),
  })
  fireEvent.click(await screen.findByRole('button', { name: 'Turn on' }))
  await vi.waitFor(() =>
    expect(calls.mock.calls.find(([, init]) => init.method === 'PUT')?.[1].body).toBe(
      '{"address":"acme-sons"}',
    ),
  )
})

test('moving everything asks first, and only offers organizations you run', async () => {
  const other = { projects: [], objectives: [] }
  const calls = show(<Org />, {
    'GET /api/me': () => json(ada),
    'GET /api/orgs': () =>
      json([
        { ...other, id: 7, name: 'Acme', role: 'admin' },
        { ...other, id: 8, name: 'Big', role: 'admin' },
        { ...other, id: 9, name: 'Theirs', role: 'write' },
      ]),
    'GET /api/orgs/7': () =>
      json({
        id: 7,
        name: 'Acme',
        role: 'admin',
        members: [{ username: 'ada', name: 'Ada', role: 'admin' }],
        invites: [],
      }),
    'GET /api/orgs/7/status': () => json({ allowed: true, page: null }),
    'POST /api/orgs/7/move': () => new Response(null, { status: 204 }),
  })
  const asked = vi.fn(() => false)
  vi.stubGlobal('confirm', asked)
  const button = await screen.findByRole('button', { name: 'Move everything' })
  expect([...screen.getByLabelText<HTMLSelectElement>('Into').options].map((o) => o.text)).toEqual([
    'Big',
  ])
  const moves = () => calls.mock.calls.filter(([path]) => path === '/api/orgs/7/move')
  fireEvent.click(button)
  expect(moves()).toEqual([])
  asked.mockReturnValue(true)
  fireEvent.click(button)
  await vi.waitFor(() =>
    expect(navigate).toHaveBeenCalledWith({ to: '/orgs/$id', params: { id: '8' } }),
  )
  expect(moves()[0]?.[1].body).toBe('{"into":8}')
})
