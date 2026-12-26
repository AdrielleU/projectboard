import { useQuery } from '@tanstack/react-query'
import { sessionsQuery } from '../api'
import { STATES } from '../states'
import { elapsed } from '../time'

export function SessionStrip() {
  const { data: sessions, error, dataUpdatedAt } = useQuery(sessionsQuery)

  return (
    <section aria-labelledby="sessions-title">
      <h2 id="sessions-title" className="mb-3 text-lg font-semibold">
        Claude sessions
      </h2>
      {error && (
        <p role="alert" className="error mb-3">
          {error.message} {sessions && 'What you see below may be old.'}
        </p>
      )}
      {sessions?.length === 0 && (
        <p className="card muted p-4">
          No sessions right now. A computer shows up here once its Claude Code hooks use a key from
          the Keys page.
        </p>
      )}
      <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {sessions?.map((session) => {
          const { label, color } = STATES[session.state]
          const urgent = session.state === 'attention'
          return (
            <li
              key={session.session_id}
              className={`card flex overflow-hidden ${urgent ? 'ring-2 ring-amber-500' : ''}`}
            >
              <span aria-hidden className="w-2 shrink-0" style={{ background: color }} />
              <div className="min-w-0 flex-1 px-4 py-3">
                <p className="truncate font-medium" title={session.project}>
                  {session.project}
                </p>
                <p className="flex justify-between gap-2 text-sm">
                  <span className={urgent ? 'font-semibold' : ''}>{label}</span>
                  <span className="muted">{elapsed(session.state_since, dataUpdatedAt)}</span>
                </p>
                <p className="muted truncate text-xs">
                  {session.host} · {session.session_id.slice(0, 8)}
                </p>
              </div>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
