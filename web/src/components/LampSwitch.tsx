import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type Lamp, lampQuery } from '../api'
import { STATES } from '../states'

function describe(lamp: Lamp): string {
  if (!lamp.connected) return 'No lamp is set up on this server, so nothing is sent.'
  if (!lamp.enabled) return 'Off. The lamp keeps its last colour.'
  return lamp.showing ? `Last sent: ${STATES[lamp.showing].label}.` : 'On. Nothing sent yet.'
}

export function LampSwitch() {
  const queryClient = useQueryClient()
  const { data: lamp, error } = useQuery(lampQuery)
  const change = useMutation({
    mutationFn: (enabled: boolean) => api<Lamp>('/lamp', 'PUT', { enabled }),
    // A check that started before the change must not overwrite it with the old value.
    onMutate: () => queryClient.cancelQueries(lampQuery),
    onSuccess: (now) => queryClient.setQueryData(lampQuery.queryKey, now),
  })
  const problem = change.error ?? error

  return (
    <section className="card flex items-center justify-between gap-4 p-4">
      <div>
        <h2 id="lamp-title" className="font-semibold">
          Lamp notifications
        </h2>
        {lamp && (
          <p className="flex items-center gap-2">
            <span
              aria-hidden
              className="size-3 shrink-0 rounded-full border border-stone-500"
              style={{ background: STATES[lamp.state].color }}
            />
            Now: {STATES[lamp.state].label}
          </p>
        )}
        <p className="muted text-sm">{lamp && describe(lamp)}</p>
        {problem && (
          <p role="alert" className="error text-sm">
            {problem.message}
          </p>
        )}
      </div>
      {lamp && (
        <button
          role="switch"
          aria-checked={lamp.enabled}
          aria-labelledby="lamp-title"
          disabled={change.isPending}
          onClick={() => change.mutate(!lamp.enabled)}
          className="flex shrink-0 items-center gap-2 rounded-full p-1 disabled:opacity-50"
        >
          <span aria-hidden className="text-sm">
            {lamp.enabled ? 'On' : 'Off'}
          </span>
          <span
            aria-hidden
            className={`flex h-7 w-12 items-center rounded-full p-1 transition-colors ${lamp.enabled ? 'justify-end bg-emerald-700 dark:bg-emerald-500' : 'bg-stone-500'}`}
          >
            <span className="size-5 rounded-full bg-white" />
          </span>
        </button>
      )}
    </section>
  )
}
