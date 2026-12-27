import { useQuery } from '@tanstack/react-query'
import { api, type OrgPeople, orgStatusQuery, type StatusSource, useWork } from '../api'
import { STATES } from '../states'
import { Problem } from './bits'

const KINDS = { folder: 'Claude folder', app: 'connected app' }

/** "Acme & Sons" gives "acme-sons". */
const addressFrom = (name: string) =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .slice(0, 50)
    .replace(/^-+|-+$/g, '')

function Page({
  org,
  address,
  allowed,
}: {
  org: OrgPeople
  address: string | null
  allowed: boolean
}) {
  const change = useWork((to: string | null) =>
    api(`/orgs/${org.id}/status/page`, 'PUT', { address: to }),
  )
  if (address && allowed)
    return (
      <div className="mt-4">
        <p>
          Status page, open to everyone who can reach this board, without a login:{' '}
          <a
            className="break-all underline"
            href={`/status/${address}`}
            target="_blank"
            rel="noreferrer"
          >
            {`${location.origin}/status/${address}`}
          </a>
        </p>
        {org.role === 'admin' && (
          <button
            className="error mt-2 underline"
            disabled={change.isPending}
            onClick={() => change.mutate(null)}
          >
            Turn the page off
          </button>
        )}
        <Problem error={change.error} />
      </div>
    )
  if (org.role !== 'admin') return null
  if (!allowed)
    return (
      <p className="muted mt-4 text-sm">
        Status pages are off on this server. The server admin turns them on with STATUS_PAGE.
      </p>
    )
  return (
    <details className="mt-4">
      <summary className="muted cursor-pointer text-sm">Status page without a login</summary>
      <form
        className="mt-2 flex flex-wrap items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          change.mutate(String(new FormData(event.currentTarget).get('address')))
        }}
      >
        <label className="flex min-w-0 flex-1 flex-col gap-1">
          Everyone who can reach this board can see the name {org.name} and one word, like
          &quot;Working&quot;. Address after {location.origin}/status/
          <input
            className="field"
            name="address"
            defaultValue={addressFrom(org.name)}
            pattern="[a-z0-9]([a-z0-9\-]*[a-z0-9])?"
            title="a-z, 0-9 and dashes"
            maxLength={50}
            autoCapitalize="none"
            required
          />
        </label>
        <button className="button" disabled={change.isPending}>
          Turn on
        </button>
      </form>
      <Problem error={change.error} />
    </details>
  )
}

function Sources({ org, sources }: { org: OrgPeople; sources: StatusSource[] }) {
  const change = useWork(
    ({ kind, name, counts }: { kind: string; name: string; counts: boolean }) =>
      api(`/orgs/${org.id}/status/source`, 'PUT', { kind, name, counts }),
  )
  return (
    <fieldset className="mt-4" disabled={change.isPending}>
      <legend className="font-medium">What of yours counts here</legend>
      <p className="muted text-sm">
        Only you see this list. Tasks of {org.name} that are due today always count.
      </p>
      {sources.length === 0 && (
        <p className="mt-2">Nothing yet. Connect a computer or an app on the Keys page first.</p>
      )}
      <ul className="mt-2">
        {sources.map(({ kind, name, org_id, org: other }) => (
          <li key={`${kind} ${name}`}>
            <label className="flex items-baseline gap-2 py-1">
              <input
                type="checkbox"
                checked={org_id === org.id}
                onChange={(event) => change.mutate({ kind, name, counts: event.target.checked })}
              />
              <span>
                {name}{' '}
                <span className="muted text-sm">
                  {KINDS[kind]}
                  {org_id !== null && org_id !== org.id && `, now counts for ${other}`}
                </span>
              </span>
            </label>
          </li>
        ))}
      </ul>
      <Problem error={change.error} />
    </fieldset>
  )
}

export function OrgStatus({ org }: { org: OrgPeople }) {
  const { data: status, error } = useQuery(orgStatusQuery(org.id))
  return (
    <section aria-labelledby="status-title">
      <h2 id="status-title" className="mb-3 text-lg font-semibold">
        Status
      </h2>
      <Problem error={error} />
      {status && (
        <div className="card p-4">
          <p className="flex items-center gap-2">
            <span
              aria-hidden
              className="size-3 shrink-0 rounded-full border border-stone-500"
              style={{ background: STATES[status.state].color }}
            />
            Now: {STATES[status.state].label}
          </p>
          {org.role !== 'read' && <Sources org={org} sources={status.sources} />}
          <Page org={org} address={status.address} allowed={status.allowed} />
        </div>
      )}
    </section>
  )
}
