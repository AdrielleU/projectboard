import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useState } from 'react'
import { api } from '../api'
import { CodeField } from '../components/CodeField'
import { afterSignIn } from '../invite'

type Next = { next: 'code' | 'setup' | 'board' }

export function Login() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [needsCode, setNeedsCode] = useState(false)
  const signIn = useMutation({
    mutationFn: (form: FormData) =>
      api<Next>('/login', 'POST', {
        username: form.get('username'),
        password: form.get('password'),
        code: form.get('code') ?? '',
      }),
    onSuccess: async ({ next }) => {
      if (next === 'code') {
        setNeedsCode(true)
        return
      }
      queryClient.clear()
      await navigate({ to: next === 'setup' ? '/setup' : afterSignIn() })
    },
  })

  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center p-6">
      <h1 className="mb-6 text-2xl font-semibold">Project board</h1>
      <form
        className="flex flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault()
          signIn.mutate(new FormData(event.currentTarget))
        }}
      >
        {/* Stays in the form for the second step, which sends both. */}
        <div className={needsCode ? 'hidden' : 'flex flex-col gap-4'}>
          <label className="flex flex-col gap-1">
            Username
            <input
              className="field"
              name="username"
              autoComplete="username"
              autoCapitalize="none"
              autoFocus
              required
            />
          </label>
          <label className="flex flex-col gap-1">
            Password
            <input
              className="field"
              name="password"
              type="password"
              autoComplete="current-password"
              required
            />
          </label>
        </div>
        {needsCode && (
          <>
            <CodeField label="Code from your authenticator app" autoFocus />
            <p className="muted text-sm">Lost your phone? Type a recovery code instead.</p>
          </>
        )}
        {signIn.error && (
          <p role="alert" className="error">
            {signIn.error.message}
          </p>
        )}
        <button className="button" disabled={signIn.isPending}>
          {needsCode ? 'Sign in' : 'Next'}
        </button>
        {needsCode && (
          <button
            type="button"
            className="underline"
            onClick={() => {
              signIn.reset()
              setNeedsCode(false)
            }}
          >
            Back
          </button>
        )}
      </form>
    </main>
  )
}
