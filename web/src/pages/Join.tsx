import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { useState } from 'react'
import { api, ApiError, type InviteFor, meQuery } from '../api'
import { Problem } from '../components/bits'
import { inviteDone, inviteToken, ROLES, signInFirst } from '../invite'

function Accept({ token, org, name }: { token: string; org: string; name: string }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const accept = useMutation({
    mutationFn: () => api<{ id: number }>('/invites/accept', 'POST', { token }),
    onSuccess: async ({ id }) => {
      inviteDone()
      await queryClient.invalidateQueries({ queryKey: ['work'] })
      await navigate({ to: '/orgs/$id', params: { id: String(id) } })
    },
  })
  return (
    <>
      <p className="muted">You are signed in as {name}.</p>
      <button className="button" disabled={accept.isPending} onClick={() => accept.mutate()}>
        Join {org}
      </button>
      <Problem error={accept.error} />
      <Link to="/" className="underline" onClick={inviteDone}>
        Go to the board
      </Link>
    </>
  )
}

function SignUp({ token }: { token: string }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const signUp = useMutation({
    mutationFn: (form: FormData) =>
      api('/invites/sign-up', 'POST', {
        token,
        name: form.get('name'),
        username: form.get('username'),
        password: form.get('password'),
      }),
    onSuccess: async () => {
      inviteDone()
      queryClient.clear()
      await navigate({ to: '/setup' })
    },
  })
  return (
    <>
      <Link to="/login" className="underline" onClick={() => signInFirst(token)}>
        I have an account here: sign in
      </Link>
      <form
        className="flex flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault()
          signUp.mutate(new FormData(event.currentTarget))
        }}
      >
        <h2 className="text-lg font-semibold">Make an account</h2>
        <label className="flex flex-col gap-1">
          Your name
          <input className="field" name="name" autoComplete="name" maxLength={100} required />
        </label>
        <label className="flex flex-col gap-1">
          Username
          <input
            className="field"
            name="username"
            autoComplete="username"
            autoCapitalize="none"
            maxLength={50}
            required
          />
        </label>
        <label className="flex flex-col gap-1">
          Password, at least 12 characters
          <input
            className="field"
            name="password"
            type="password"
            autoComplete="new-password"
            minLength={12}
            maxLength={200}
            required
          />
        </label>
        <Problem error={signUp.error} />
        <button className="button" disabled={signUp.isPending}>
          Next: set up your authenticator app
        </button>
      </form>
    </>
  )
}

export function Join() {
  const [token] = useState(inviteToken)
  const invite = useQuery({
    queryKey: ['invite', token],
    queryFn: () => api<InviteFor>('/invites/look', 'POST', { token }),
    enabled: token !== '',
    staleTime: Infinity, // joining uses it up, and the page must not say so before it moves on
  })
  const me = useQuery(meQuery)
  const signedOut = me.error instanceof ApiError && me.error.status === 401
  const half = me.data && !me.data.mfa_ready // signed in, but the authenticator app is not set up
  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center gap-4 p-6">
      {invite.data ? (
        <>
          <h1 className="text-2xl font-semibold">Join {invite.data.org}</h1>
          <p>
            {invite.data.invited_by} invites you to this organization. Your role:{' '}
            {ROLES[invite.data.role]}.
          </p>
          {me.data?.mfa_ready && <Accept token={token} org={invite.data.org} name={me.data.name} />}
          {(signedOut || half) && <SignUp token={token} />}
          {!signedOut && <Problem error={me.error} />}
        </>
      ) : (
        <>
          <h1 className="text-2xl font-semibold">Invite</h1>
          {!token && <p>This link is not complete. Copy the whole link and open it again.</p>}
          <Problem error={invite.error} />
          <Link to="/" className="underline" onClick={inviteDone}>
            Go to the board
          </Link>
        </>
      )}
    </main>
  )
}
