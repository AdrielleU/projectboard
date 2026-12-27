import type { QueryClient } from '@tanstack/react-query'
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  lazyRouteComponent,
  Link,
  redirect,
} from '@tanstack/react-router'
import { ApiError, meQuery } from './api'
import { Account } from './pages/Account'
import { Board } from './pages/Board'
import { Home } from './pages/Home'
import { Join } from './pages/Join'
import { Keys } from './pages/Keys'
import { Login } from './pages/Login'
import { Notifications } from './pages/Notifications'
import { Org } from './pages/Org'
import { Setup } from './pages/Setup'
import { Status } from './pages/Status'
import { Shell } from './Shell'

const root = createRootRouteWithContext<{ queryClient: QueryClient }>()({
  notFoundComponent: () => (
    <main className="mx-auto max-w-5xl p-6">
      <h1 className="text-xl font-semibold">Page not found</h1>
      <Link to="/" className="underline">
        Go to the board
      </Link>
    </main>
  ),
})

const login = createRoute({ getParentRoute: () => root, path: '/login', component: Login })
// Works without a login: it may only ever ask for /api/status/ADDRESS.
const status = createRoute({
  getParentRoute: () => root,
  path: '/status/$address',
  component: Status,
})
// The address from before each organization had its own page: a screen may still be showing it.
const oldStatus = createRoute({
  getParentRoute: () => root,
  path: '/status',
  component: () => (
    <main className="flex min-h-dvh items-center justify-center p-6 text-center">
      <p>
        Every organization has its own status page now. You find its address on the board, under
        &quot;People and settings&quot;.
      </p>
    </main>
  ),
})

// An invite link. The secret is behind the #, which browsers never send to a server.
const join = createRoute({ getParentRoute: () => root, path: '/join', component: Join })

async function whoAmI(queryClient: QueryClient) {
  try {
    return await queryClient.ensureQueryData(meQuery)
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) throw redirect({ to: '/login' })
    throw error
  }
}

const setup = createRoute({
  getParentRoute: () => root,
  path: '/setup',
  beforeLoad: async ({ context }) => {
    const me = await whoAmI(context.queryClient)
    if (me.mfa_ready) throw redirect({ to: '/' })
  },
  component: Setup,
})

const signedIn = createRoute({
  getParentRoute: () => root,
  id: 'signed-in',
  beforeLoad: async ({ context }) => {
    const me = await whoAmI(context.queryClient)
    if (!me.mfa_ready) throw redirect({ to: '/setup' })
  },
  errorComponent: ({ error }) => (
    <main className="mx-auto max-w-5xl p-6">
      <p role="alert" className="error">
        {error instanceof Error ? error.message : 'Something went wrong'}
      </p>
      <button className="button mt-4" onClick={() => location.reload()}>
        Try again
      </button>
    </main>
  ),
  component: Shell,
})

const home = createRoute({ getParentRoute: () => signedIn, path: '/', component: Home })
const keys = createRoute({ getParentRoute: () => signedIn, path: '/keys', component: Keys })
const account = createRoute({
  getParentRoute: () => signedIn,
  path: '/account',
  component: Account,
})

const notifications = createRoute({
  getParentRoute: () => signedIn,
  path: '/notifications',
  component: Notifications,
})

const org = createRoute({ getParentRoute: () => signedIn, path: '/orgs/$id', component: Org })
const board = createRoute({
  getParentRoute: () => signedIn,
  path: '/projects/$id',
  component: Board,
})
const task = createRoute({
  getParentRoute: () => signedIn,
  path: '/tasks/$id',
  // Loaded when needed: only this page uses the Markdown code.
  component: lazyRouteComponent(() => import('./pages/Task'), 'Task'),
})

export const makeRouter = (queryClient: QueryClient) =>
  createRouter({
    routeTree: root.addChildren([
      login,
      join,
      status,
      oldStatus,
      setup,
      signedIn.addChildren([home, keys, account, notifications, org, board, task]),
    ]),
    context: { queryClient },
  })

declare module '@tanstack/react-router' {
  interface Register {
    router: ReturnType<typeof makeRouter>
  }
}
