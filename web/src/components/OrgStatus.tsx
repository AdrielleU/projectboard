import { useQuery } from '@tanstack/react-query'
import { api, type OrgPeople, orgStatusQuery, useWork } from '../api'
import { STATES } from '../states'
import { Problem } from './bits'

/** "Acme & Sons" gives "acme-sons". */
const addressFrom = (name: string) =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .slice(0, 50)
    .replace(/^-+|-+$/g, '')

export function OrgStatus({ org }: { org: OrgPeople }) {
  const { data: status, error } = useQuery(orgStatusQuery(org.id))
  const change = useWork((address: string | null) =>
    api(`/orgs/${org.id}/status`, 'PUT', { address }),
  )
  const admin = org.role === 'admin'
  const page = status?.allowed ? status.page : null
  if (status && !page && !(admin && status.allowed)) return null
  return (
    <section aria-labelledby="status-title">
      <h2 id="status-title" className="mb-3 text-lg font-semibold">
        Status page
      </h2>
      <div className="card flex flex-col gap-3 p-4">
        {page && (
          <>
            <p className="flex items-center gap-2">
              <span
                aria-hidden
                className="size-3 shrink-0 rounded-full border border-stone-500"
                style={{ background: STATES[page.state].color }}
              />
              Now: {STATES[page.state].label}
            </p>
            <a
              className="break-all underline"
              href={`/status/${page.address}`}
              target="_blank"
              rel="noreferrer"
            >
              {`${location.origin}/status/${page.address}`}
            </a>
            <p className="muted text-sm">
              Shows the Claude sessions of {page.shows}, without a login. On an iPhone: open it in
              Safari, then Share, &quot;Add to Home Screen&quot;.
            </p>
            {admin && (
              <button
                className="error self-start underline"
                disabled={change.isPending}
                onClick={() => change.mutate(null)}
              >
                Turn it off
              </button>
            )}
          </>
        )}
        {status && !page && (
          <form
            className="flex flex-col gap-3"
            onSubmit={(event) => {
              event.preventDefault()
              change.mutate(String(new FormData(event.currentTarget).get('address')))
            }}
          >
            <p>
              One word for a spare screen or your phone: what your Claude sessions are doing.
              Everyone who can open this board&apos;s address can see it without a login, with the
              name {org.name}.
            </p>
            <div className="flex flex-wrap items-end gap-2">
              <label className="flex min-w-0 flex-1 flex-col gap-1">
                Address: {location.host}/status/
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
            </div>
          </form>
        )}
        <Problem error={change.error ?? error} />
      </div>
    </section>
  )
}
