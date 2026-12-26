import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { api, mfaQuery } from '../api'
import { CodeField } from '../components/CodeField'

export function Account() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const { data: mfa, error } = useQuery(mfaQuery)
  const replace = useMutation({
    mutationFn: (code: string) => api('/mfa/replace', 'POST', { code }),
    onSuccess: async () => {
      queryClient.clear()
      await navigate({ to: '/setup' })
    },
  })
  const problem = replace.error ?? error

  return (
    <div className="flex max-w-md flex-col gap-4">
      <h1 className="text-xl font-semibold">Account</h1>
      <h2 className="text-lg font-semibold">New phone or new recovery codes</h2>
      <p>
        This removes the authenticator app you use now, signs you out everywhere else, and sets up a
        new one with new recovery codes.{' '}
        {mfa && `You have ${mfa.recovery_codes_left} recovery codes left.`}
      </p>
      <form
        className="flex flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault()
          replace.mutate(String(new FormData(event.currentTarget).get('code')))
        }}
      >
        <CodeField label="Code from your current app, or a recovery code" />
        {problem && (
          <p role="alert" className="error">
            {problem.message}
          </p>
        )}
        <button className="button self-start" disabled={replace.isPending}>
          Start over
        </button>
      </form>
    </div>
  )
}
