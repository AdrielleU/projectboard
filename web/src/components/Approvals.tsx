import { useQuery } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'
import { type Approval, api, approvalsQuery, useWork } from '../api'
import { Problem } from './bits'
import { CodeField } from './CodeField'

/** What Claude asks to do with an organization. Takes no space when there is nothing. */
export function Approvals() {
  const { data, error } = useQuery(approvalsQuery)
  // While a code is being typed, the list stays as it was: the code approves only what was on screen.
  const [held, setHeld] = useState<Approval[] | null>(null)
  const [code, setCode] = useState(0) // a new number empties the field
  const done = () => {
    setHeld(null)
    setCode((n) => n + 1)
  }
  const approve = useWork((body: { ids: number[]; code: string }) =>
    api('/approvals/approve', 'POST', body),
  )
  const refuse = useWork((id: number) => api(`/approvals/${id}`, 'DELETE'))
  const shown = held ?? data ?? []
  if (!error && !shown.length) return null

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const typed = String(new FormData(event.currentTarget).get('code'))
    approve.mutate({ ids: shown.map(({ id }) => id), code: typed }, { onSettled: done })
  }

  return (
    <section aria-labelledby="approvals-title">
      <h2 id="approvals-title" className="mb-3 text-lg font-semibold">
        Claude asks for your approval
      </h2>
      <Problem error={error} />
      {!!shown.length && (
        <div className="card overflow-hidden">
          <ul className="divide-y divide-stone-200 dark:divide-stone-800">
            {shown.map(({ id, text, asked_by }) => (
              <li key={id} className="flex">
                <div className="min-w-0 flex-1 px-4 py-3">
                  <p className="font-medium break-words">{text}</p>
                  <p className="muted text-sm">asked with the key {asked_by}</p>
                </div>
                <button
                  className="shrink-0 px-4 py-3 underline"
                  aria-label={`Refuse: ${text}`}
                  disabled={approve.isPending || refuse.isPending}
                  onClick={() => refuse.mutate(id, { onSettled: done })}
                >
                  Refuse
                </button>
              </li>
            ))}
          </ul>
          <form
            onSubmit={submit}
            onInput={() => setHeld(shown)}
            className="flex flex-col gap-3 border-t border-stone-200 p-4 dark:border-stone-800"
          >
            <CodeField key={code} label="Code from your authenticator app" />
            <Problem error={approve.error ?? refuse.error} />
            <button className="button self-start" disabled={approve.isPending}>
              {shown.length === 1 ? 'Approve' : `Approve all ${shown.length}`}
            </button>
          </form>
        </div>
      )}
    </section>
  )
}
