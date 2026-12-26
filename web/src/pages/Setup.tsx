import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { api } from '../api'
import { CodeField } from '../components/CodeField'

function RecoveryCodes({ codes }: { codes: string[] }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  return (
    <>
      <h1 className="text-2xl font-semibold">Save your recovery codes</h1>
      <p>
        If you lose your phone, one of these gets you in instead of a code from the app. Each works
        once. Keep them in your password manager: they are not shown again.
      </p>
      <pre className="card p-4 text-center leading-7 select-all">{codes.join('\n')}</pre>
      <button
        className="button"
        onClick={async () => {
          queryClient.clear()
          await navigate({ to: '/' })
        }}
      >
        I saved them
      </button>
    </>
  )
}

export function Setup() {
  const { data: setup, error } = useQuery({
    queryKey: ['mfa-setup'],
    queryFn: () => api<{ qr: string; key: string }>('/mfa/setup', 'POST'),
    staleTime: Infinity,
    gcTime: 0, // the secret should not stay in memory after this page
  })
  const confirm = useMutation({
    mutationFn: (code: string) =>
      api<{ recovery_codes: string[] }>('/mfa/confirm', 'POST', { code }),
  })
  const problem = confirm.error ?? error

  return (
    <main className="mx-auto flex min-h-dvh max-w-sm flex-col justify-center gap-4 p-6">
      {confirm.data ? (
        <RecoveryCodes codes={confirm.data.recovery_codes} />
      ) : (
        <>
          <h1 className="text-2xl font-semibold">Set up your authenticator app</h1>
          <p>
            From now on, signing in takes your password and a code from your phone. Scan this with
            an authenticator app, then type the code it shows.
          </p>
          {setup && (
            <>
              <img
                className="self-center rounded-lg"
                src={setup.qr}
                alt="QR code for your authenticator app"
              />
              <details className="text-sm">
                <summary>Can&apos;t scan it?</summary>
                <p className="mt-2">Type this key into the app:</p>
                <code className="break-all select-all">{setup.key}</code>
              </details>
              <form
                className="flex flex-col gap-4"
                onSubmit={(event) => {
                  event.preventDefault()
                  confirm.mutate(String(new FormData(event.currentTarget).get('code')))
                }}
              >
                <CodeField label="Code from the app" autoFocus />
                <button className="button" disabled={confirm.isPending}>
                  Confirm
                </button>
              </form>
            </>
          )}
          {problem && (
            <p role="alert" className="error">
              {problem.message}
            </p>
          )}
        </>
      )}
    </main>
  )
}
