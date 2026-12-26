import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type Key, keysQuery, type NewKey, type Purpose } from '../api'
import { day } from '../time'

const PURPOSES: Record<Purpose, string> = {
  // The first one is chosen at the start.
  tasks: 'Claude: sessions and tasks',
  sessions: 'Claude: sessions only',
  notices: 'Approvals and alerts from an app',
}

function KeyRow({ item }: { item: Key }) {
  const queryClient = useQueryClient()
  const revoke = useMutation({
    mutationFn: () => api(`/keys/${item.id}`, 'DELETE'),
    onSettled: () => queryClient.invalidateQueries(keysQuery),
  })
  const expired = Date.parse(item.expires_at) < Date.parse(new Date().toISOString())

  return (
    <li className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
      <div className="min-w-0">
        <p className="truncate font-medium">{item.name}</p>
        <p className="muted text-sm">
          {PURPOSES[item.purpose]} · {expired ? 'Expired' : 'Expires'} {day(item.expires_at)} ·{' '}
          {item.last_used_at ? `last used ${day(item.last_used_at)}` : 'never used'}
        </p>
        {revoke.error && (
          <p role="alert" className="error text-sm">
            {revoke.error.message}
          </p>
        )}
      </div>
      <button
        className="error rounded-md px-3 py-1.5 underline"
        aria-label={`Revoke ${item.name}`}
        disabled={revoke.isPending}
        onClick={() => {
          if (confirm(`Revoke "${item.name}"? Whatever uses it stops reporting at once.`))
            revoke.mutate()
        }}
      >
        Revoke
      </button>
    </li>
  )
}

export function Keys() {
  const queryClient = useQueryClient()
  const { data: keys, error } = useQuery(keysQuery)
  const create = useMutation({
    mutationFn: (key: { name: string; purpose: string }) => api<NewKey>('/keys', 'POST', key),
    onSuccess: () => queryClient.invalidateQueries(keysQuery),
  })

  return (
    <div className="flex max-w-2xl flex-col gap-6">
      <div>
        <h1 className="text-xl font-semibold">Keys</h1>
        <p className="muted">
          A computer or an app uses a key to reach this board. One key per computer or app is
          enough, and it stops after 90 days. With “sessions and tasks”, Claude reports its sessions
          and works on the tasks you can see, but can&apos;t delete them. The others only report.
        </p>
      </div>

      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          const form = event.currentTarget
          const data = new FormData(form)
          create.mutate(
            { name: String(data.get('name')), purpose: String(data.get('purpose')) },
            { onSuccess: () => form.reset() },
          )
        }}
      >
        <label className="flex flex-1 flex-col gap-1">
          Computer or app
          <input className="field" name="name" maxLength={100} required />
        </label>
        <label className="flex flex-col gap-1">
          For
          <select className="field" name="purpose">
            {Object.entries(PURPOSES).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <button className="button" disabled={create.isPending}>
          Create key
        </button>
      </form>

      {(create.error ?? error) && (
        <p role="alert" className="error">
          {(create.error ?? error)?.message}
        </p>
      )}
      {create.data && (
        <div role="status" className="card border-amber-500 p-4 dark:border-amber-500">
          <p className="font-medium">Copy the key for {create.data.name} now</p>
          <p className="muted text-sm">It is not shown again.</p>
          <code className="mt-2 block break-all select-all">{create.data.key}</code>
        </div>
      )}

      {keys?.length === 0 && <p className="card muted p-4">No keys yet.</p>}
      {!!keys?.length && (
        <ul className="card divide-y divide-stone-200 dark:divide-stone-800">
          {keys.map((item) => (
            <KeyRow key={item.id} item={item} />
          ))}
        </ul>
      )}
    </div>
  )
}
