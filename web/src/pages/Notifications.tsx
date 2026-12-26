import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, type Notify, type NotifyEvent, notifyQuery, type TestResult } from '../api'
import { browserName, canPush, subscribe } from '../push'
import { day } from '../time'

const EVENTS: [NotifyEvent, string][] = [
  ['approval', 'An approval is waiting'],
  ['alert', 'An alert'],
  ['deadline', 'Tasks due today (in the morning)'],
  ['session', 'Claude has waited a minute for you'],
]

function Choices({ saved }: { saved: Notify }) {
  const queryClient = useQueryClient()
  const [email, setEmail] = useState(saved.email ?? '')
  const [byEmail, setByEmail] = useState(saved.email_events)
  const [byPush, setByPush] = useState(saved.push_events)
  const save = useMutation({
    mutationFn: () =>
      api('/notify', 'PUT', {
        email: email.trim() || null,
        email_events: byEmail,
        push_events: byPush,
      }),
    onSuccess: () => queryClient.invalidateQueries(notifyQuery),
  })
  const toggle = (events: NotifyEvent[], event: NotifyEvent) =>
    events.includes(event) ? events.filter((other) => other !== event) : [...events, event]

  return (
    <form
      className="flex flex-col gap-4"
      onChange={() => save.reset()}
      onSubmit={(event) => {
        event.preventDefault()
        save.mutate()
      }}
    >
      <label className="flex max-w-md flex-col gap-1">
        Email address
        <input
          className="field"
          type="email"
          maxLength={254}
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
      </label>
      {!saved.email_ready && (
        <p className="muted text-sm">Email is not set up on this server yet, so none is sent.</p>
      )}
      <table className="card w-full">
        <thead>
          <tr className="text-sm">
            <th className="px-4 py-2 text-left font-medium">Tell me about</th>
            <th className="w-20 py-2 font-medium">Email</th>
            <th className="w-20 py-2 font-medium">Push</th>
          </tr>
        </thead>
        <tbody>
          {EVENTS.map(([event, label]) => (
            <tr key={event} className="border-t border-stone-200 dark:border-stone-800">
              <th scope="row" className="px-4 py-3 text-left font-normal">
                {label}
              </th>
              {(
                [
                  ['email', byEmail, setByEmail],
                  ['push', byPush, setByPush],
                ] as const
              ).map(([channel, chosen, set]) => (
                <td key={channel} className="text-center">
                  <input
                    type="checkbox"
                    className="size-5"
                    aria-label={`${label}, by ${channel}`}
                    checked={chosen.includes(event)}
                    onChange={() => set(toggle(chosen, event))}
                  />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="flex items-center gap-3">
        <button className="button" disabled={save.isPending}>
          Save
        </button>
        {save.isSuccess && <span role="status">Saved</span>}
        {save.error && (
          <span role="alert" className="error">
            {save.error.message}
          </span>
        )}
      </div>
    </form>
  )
}

function Browsers({ saved }: { saved: Notify }) {
  const queryClient = useQueryClient()
  const refresh = () => queryClient.invalidateQueries(notifyQuery)
  const add = useMutation({
    mutationFn: async (key: string) =>
      api('/notify/devices', 'POST', { ...(await subscribe(key)), name: browserName() }),
    onSuccess: refresh,
  })
  const remove = useMutation({
    mutationFn: (id: number) => api(`/notify/devices/${id}`, 'DELETE'),
    onSettled: refresh,
  })
  const problem = add.error ?? remove.error

  return (
    <section aria-labelledby="browsers-title" className="flex flex-col gap-3">
      <h2 id="browsers-title" className="text-lg font-semibold">
        Push on this phone or browser
      </h2>
      {!saved.push_key ? (
        <p className="muted">Push is not set up on this server yet.</p>
      ) : canPush() ? (
        <button
          className="button self-start"
          disabled={add.isPending}
          onClick={() => saved.push_key && add.mutate(saved.push_key)}
        >
          Turn on push here
        </button>
      ) : (
        <p className="muted">
          This browser can&apos;t get push messages from here. On an iPhone or iPad, first add the
          board to the home screen (Share, Add to Home Screen) and open it from there. The board
          must be open over HTTPS.
        </p>
      )}
      {problem && (
        <p role="alert" className="error">
          {problem.message}
        </p>
      )}
      {!!saved.devices.length && (
        <ul className="card divide-y divide-stone-200 dark:divide-stone-800">
          {saved.devices.map((device) => (
            <li key={device.id} className="flex items-center justify-between gap-2 px-4 py-3">
              <span>
                {device.name} <span className="muted text-sm">since {day(device.created_at)}</span>
              </span>
              <button
                className="error underline"
                aria-label={`Remove ${device.name}`}
                disabled={remove.isPending}
                onClick={() => remove.mutate(device.id)}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function Test() {
  const test = useMutation({
    mutationFn: () => api<TestResult[]>('/notify/test', 'POST', undefined, 90_000),
  })
  return (
    <section className="flex flex-col gap-3">
      <button className="button self-start" disabled={test.isPending} onClick={() => test.mutate()}>
        {test.isPending ? 'Sending…' : 'Send a test'}
      </button>
      <div role="status">
        {test.data?.length === 0 && 'Nowhere to send it: save an address or turn on push first.'}
        {test.data?.map((result, index) => (
          <p key={index} className={result.problem && 'error'}>
            {result.to}: {result.problem || 'sent, it should arrive in a moment'}
          </p>
        ))}
      </div>
      {test.error && (
        <p role="alert" className="error">
          {test.error.message}
        </p>
      )}
    </section>
  )
}

export function Notifications() {
  const { data: saved, error } = useQuery(notifyQuery)
  return (
    <div className="flex max-w-2xl flex-col gap-8">
      <h1 className="text-xl font-semibold">Notifications</h1>
      {error && (
        <p role="alert" className="error">
          {error.message}
        </p>
      )}
      {saved && (
        <>
          <Choices saved={saved} />
          <Browsers saved={saved} />
          <Test />
        </>
      )}
    </div>
  )
}
