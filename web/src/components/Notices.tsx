import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type Notice, noticesQuery } from '../api'
import { STATES } from '../states'
import { elapsed } from '../time'

function Row({ notice, now }: { notice: Notice; now: number }) {
  const queryClient = useQueryClient()
  const dismiss = useMutation({
    mutationFn: () => api(`/notices/${notice.id}/dismiss`, 'POST'),
    onSettled: () => queryClient.invalidateQueries(noticesQuery),
  })
  const { label, color } = STATES[notice.kind]

  return (
    <li className="flex">
      <span
        aria-hidden
        className="w-2 shrink-0"
        style={{ background: notice.urgent ? color : undefined }}
      />
      <div className="min-w-0 flex-1 px-4 py-3">
        <p className="font-medium break-words">
          {notice.link ? (
            <a className="underline" href={notice.link} target="_blank" rel="noreferrer">
              {notice.title}
            </a>
          ) : (
            notice.title
          )}
        </p>
        <p className="muted text-sm">
          {notice.urgent ? label : 'Warning'} · {notice.source} · {elapsed(notice.opened_at, now)}
        </p>
        {dismiss.error && (
          <p role="alert" className="error text-sm">
            {dismiss.error.message}
          </p>
        )}
      </div>
      <button
        className="shrink-0 px-4 py-3 underline"
        aria-label={`Dismiss ${notice.title}`}
        disabled={dismiss.isPending}
        onClick={() => dismiss.mutate()}
      >
        Dismiss
      </button>
    </li>
  )
}

/** Approvals and alerts. Takes no space when nothing is waiting. */
export function Notices() {
  const { data: notices, error, dataUpdatedAt } = useQuery(noticesQuery)
  if (!error && !notices?.length) return null

  return (
    <section aria-labelledby="notices-title">
      <h2 id="notices-title" className="mb-3 text-lg font-semibold">
        Waiting for you
      </h2>
      {error && (
        <p role="alert" className="error mb-3">
          {error.message} {notices && 'What you see below may be old.'}
        </p>
      )}
      {!!notices?.length && (
        <ul className="card divide-y divide-stone-200 overflow-hidden dark:divide-stone-800">
          {notices.map((notice) => (
            <Row key={notice.id} notice={notice} now={dataUpdatedAt} />
          ))}
        </ul>
      )}
    </section>
  )
}
