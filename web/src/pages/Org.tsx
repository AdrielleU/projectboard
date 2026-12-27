import { useQuery, useSuspenseQuery } from '@tanstack/react-query'
import { useNavigate, useParams } from '@tanstack/react-router'
import { useState } from 'react'
import { api, meQuery, orgQuery, type OrgPeople, orgsQuery, type Role, useWork } from '../api'
import { Problem } from '../components/bits'
import { OrgProjects } from '../components/Work'
import { OrgStatus } from '../components/OrgStatus'
import { inviteLink, ROLES } from '../invite'
import { day } from '../time'

const roles = Object.entries(ROLES) as [Role, string][]

function RoleOptions() {
  return roles.map(([role, words]) => (
    <option key={role} value={role}>
      {words}
    </option>
  ))
}

function People({ org, me }: { org: OrgPeople; me: string }) {
  const navigate = useNavigate()
  const change = useWork(({ username, role }: { username: string; role: Role }) =>
    api(`/orgs/${org.id}/members/${username}`, 'PATCH', { role }),
  )
  const remove = useWork((username: string) => api(`/orgs/${org.id}/members/${username}`, 'DELETE'))
  const busy = change.isPending || remove.isPending
  return (
    <section aria-labelledby="people-title">
      <h2 id="people-title" className="mb-3 text-lg font-semibold">
        People
      </h2>
      <ul className="card divide-y divide-stone-200 dark:divide-stone-800">
        {org.members.map(({ username, name, role }) => (
          <li key={username} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2">
            <span className="min-w-0 flex-1">
              {name} <span className="muted text-sm">{username === me ? 'you' : username}</span>
            </span>
            {org.role === 'admin' ? (
              <select
                className="field w-auto!"
                aria-label={`Role of ${name}`}
                value={role}
                disabled={busy}
                onChange={(event) => change.mutate({ username, role: event.target.value as Role })}
              >
                <RoleOptions />
              </select>
            ) : (
              <span className="muted text-sm">{ROLES[role]}</span>
            )}
            {(org.role === 'admin' || username === me) && (
              <button
                className="error rounded-md px-3 py-1.5 underline"
                aria-label={username === me ? `Leave ${org.name}` : `Remove ${name}`}
                disabled={busy}
                onClick={() => {
                  const what =
                    username === me
                      ? `Leave ${org.name}? Your open tasks there will belong to nobody.`
                      : `Remove ${name} from ${org.name}? Their open tasks there will belong to nobody.`
                  if (confirm(what))
                    remove.mutate(username, {
                      onSuccess: () => username === me && navigate({ to: '/' }),
                    })
                }}
              >
                {username === me ? 'Leave' : 'Remove'}
              </button>
            )}
          </li>
        ))}
      </ul>
      <Problem error={change.error ?? remove.error} />
    </section>
  )
}

function Invites({ org }: { org: OrgPeople }) {
  const [copied, setCopied] = useState(false)
  const create = useWork((role: string) =>
    api<{ token: string }>(`/orgs/${org.id}/invites`, 'POST', { role }),
  )
  const takeBack = useWork((id: number) => api(`/orgs/${org.id}/invites/${id}`, 'DELETE'))
  const link = create.data && inviteLink(create.data.token)
  return (
    <section aria-labelledby="invite-title">
      <h2 id="invite-title" className="mb-3 text-lg font-semibold">
        Invite someone
      </h2>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          setCopied(false)
          create.mutate(String(new FormData(event.currentTarget).get('role')))
        }}
      >
        <label className="flex flex-col gap-1">
          Their role
          <select className="field" name="role" defaultValue="write">
            <RoleOptions />
          </select>
        </label>
        <button className="button" disabled={create.isPending}>
          Make an invite link
        </button>
      </form>
      <Problem error={create.error} />
      {link && (
        <div className="card mt-3 flex flex-col gap-2 p-4" role="status">
          <p>
            Send this link to one person. It works once, for 7 days, and is not shown again. Whoever
            has it can join.
          </p>
          <code className="break-all select-all">{link}</code>
          <button
            className="button self-start"
            onClick={() => navigator.clipboard.writeText(link).then(() => setCopied(true))}
          >
            {copied ? 'Copied' : 'Copy'}
          </button>
        </div>
      )}
      {org.invites.length > 0 && (
        <>
          <h3 className="mt-4 mb-2 font-medium">Open invites</h3>
          <ul className="card divide-y divide-stone-200 dark:divide-stone-800">
            {org.invites.map((invite) => (
              <li key={invite.id} className="flex flex-wrap items-center gap-x-4 px-4 py-2">
                <span className="flex-1">
                  {ROLES[invite.role]}{' '}
                  <span className="muted text-sm">
                    from {invite.invited_by}, until {day(invite.expires_at)}
                  </span>
                </span>
                <button
                  className="error rounded-md px-3 py-1.5 underline"
                  disabled={takeBack.isPending}
                  onClick={() => takeBack.mutate(invite.id)}
                >
                  Take back
                </button>
              </li>
            ))}
          </ul>
          <Problem error={takeBack.error} />
        </>
      )}
    </section>
  )
}

function MoveAll({ org, others }: { org: OrgPeople; others: { id: number; name: string }[] }) {
  const navigate = useNavigate()
  const move = useWork((into: number) => api(`/orgs/${org.id}/move`, 'POST', { into }))
  const losing = org.members.length - 1
  return (
    <details>
      <summary className="muted cursor-pointer text-sm">
        Move everything into another organization
      </summary>
      <form
        className="mt-2 flex flex-col gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          const into = Number(new FormData(event.currentTarget).get('into'))
          const name = others.find((one) => one.id === into)?.name
          if (
            confirm(`Move everything in ${org.name} into ${name}? ${org.name} is gone afterwards.`)
          )
            move.mutate(into, {
              onSuccess: () => navigate({ to: '/orgs/$id', params: { id: String(into) } }),
            })
        }}
      >
        <p>
          All projects, tasks and comments go there, under the name {org.name}. Task numbers stay
          the same. Then this organization is gone.
        </p>
        {losing > 0 && (
          <p>
            Its people do not move. Whoever is not in the other organization loses access: invite
            them there if they need it.
          </p>
        )}
        <label className="flex flex-col gap-1">
          Into
          <select className="field" name="into">
            {others.map(({ id, name }) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <button className="button self-start" disabled={move.isPending}>
          Move everything
        </button>
        <Problem error={move.error} />
      </form>
    </details>
  )
}

function Settings({ org, others }: { org: OrgPeople; others: { id: number; name: string }[] }) {
  const navigate = useNavigate()
  const rename = useWork((name: string) => api(`/orgs/${org.id}`, 'PATCH', { name }))
  const remove = useWork((name: string) => api(`/orgs/${org.id}/delete`, 'POST', { name }))
  return (
    <section aria-labelledby="settings-title" className="flex flex-col gap-4">
      <h2 id="settings-title" className="text-lg font-semibold">
        Settings
      </h2>
      <form
        className="flex items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          rename.mutate(String(new FormData(event.currentTarget).get('name')))
        }}
      >
        <label className="flex flex-1 flex-col gap-1">
          Name
          <input
            key={org.name}
            className="field"
            name="name"
            defaultValue={org.name}
            maxLength={100}
            required
          />
        </label>
        <button className="button" disabled={rename.isPending}>
          Rename
        </button>
      </form>
      <Problem error={rename.error} />
      {others.length > 0 && <MoveAll org={org} others={others} />}
      <details>
        <summary className="error cursor-pointer text-sm">Delete this organization</summary>
        <form
          className="mt-2 flex flex-col gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            remove.mutate(String(new FormData(event.currentTarget).get('confirm')), {
              onSuccess: () => navigate({ to: '/' }),
            })
          }}
        >
          <label className="flex flex-col gap-1">
            This deletes all its projects, tasks and comments, for everyone. Nothing brings them
            back. Type {org.name} to go on:
            <input className="field" name="confirm" autoComplete="off" required />
          </label>
          <button className="button self-start" disabled={remove.isPending}>
            Delete for good
          </button>
          <Problem error={remove.error} />
        </form>
      </details>
    </section>
  )
}

export function Org() {
  const id = Number(useParams({ from: '/signed-in/orgs/$id' }).id)
  const { data: me } = useSuspenseQuery(meQuery)
  const { data: org, error } = useQuery(orgQuery(id))
  const { data: orgs } = useQuery(orgsQuery)
  const work = orgs?.find((one) => one.id === id)
  if (!org) return <Problem error={error} />
  return (
    <div className="flex max-w-3xl flex-col gap-8">
      <h1 className="text-xl font-semibold">{org.name}</h1>
      <Problem error={error} />
      {work && (
        <section aria-labelledby="projects-title">
          <h2 id="projects-title" className="mb-3 text-lg font-semibold">
            Projects
          </h2>
          <div className="card p-4">
            <OrgProjects org={work} />
          </div>
        </section>
      )}
      <OrgStatus org={org} />
      <People org={org} me={me.username} />
      {org.role === 'admin' && (
        <>
          <Invites key={org.id} org={org} />
          <Settings
            key={`settings ${org.id}`}
            org={org}
            others={(orgs ?? []).filter((one) => one.id !== id && one.role === 'admin')}
          />
        </>
      )}
    </div>
  )
}
