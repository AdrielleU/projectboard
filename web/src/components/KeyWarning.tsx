import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { keysQuery } from '../api'
import { day } from '../time'

/** An app whose key has ended goes silent, which looks the same as "nothing is waiting". */
export function KeyWarning() {
  const { data: keys } = useQuery(keysQuery)
  const ending = keys?.filter((key) => key.ending) ?? []
  if (!ending.length) return null

  return (
    <div role="alert" className="card border-amber-500 p-4 dark:border-amber-500">
      {ending.map((key) => (
        <p key={key.id}>
          The key <strong>{key.name}</strong>{' '}
          {Date.parse(key.expires_at) < Date.parse(new Date().toISOString())
            ? 'ended on'
            : 'ends on'}{' '}
          {day(key.expires_at)}.
        </p>
      ))}
      <p className="muted text-sm">
        What uses it can&apos;t report here after that. Make a new one with the same name on the{' '}
        <Link to="/keys" className="underline">
          Keys page
        </Link>
        , or revoke it if nothing uses it.
      </p>
    </div>
  )
}
