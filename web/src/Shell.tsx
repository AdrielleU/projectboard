import { useMutation, useQueryClient, useSuspenseQuery } from '@tanstack/react-query'
import { Link, Outlet, useNavigate } from '@tanstack/react-router'
import { api, meQuery } from './api'

const tab = 'rounded-md px-3 py-1.5 hover:bg-stone-200 dark:hover:bg-stone-800'
const active = { className: 'bg-stone-200 font-medium dark:bg-stone-800' }

export function Shell() {
  const { data: me } = useSuspenseQuery(meQuery)
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const signOut = useMutation({
    mutationFn: () => api('/logout', 'POST'),
    onSuccess: async () => {
      await navigate({ to: '/login' })
      queryClient.clear()
    },
  })

  return (
    <>
      <header className="border-b border-stone-200 dark:border-stone-800">
        <nav className="mx-auto flex max-w-6xl flex-wrap items-center gap-2 px-4 py-3">
          <Link to="/" className={tab} activeProps={active} activeOptions={{ exact: true }}>
            Board
          </Link>
          <Link to="/keys" className={tab} activeProps={active}>
            Keys
          </Link>
          <Link to="/notifications" className={tab} activeProps={active}>
            Notifications
          </Link>
          <Link to="/account" className={`${tab} ml-auto`} activeProps={active}>
            {me.name}
          </Link>
          <button className={tab} onClick={() => signOut.mutate()} disabled={signOut.isPending}>
            Sign out
          </button>
        </nav>
        {signOut.error && (
          <p role="alert" className="error mx-auto max-w-6xl px-4 pb-3 text-sm">
            {signOut.error.message}
          </p>
        )}
      </header>
      <main className="mx-auto max-w-6xl px-4 py-6">
        <Outlet />
      </main>
    </>
  )
}
