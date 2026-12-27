import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { useDeferredValue, useState } from 'react'
import {
  api,
  deadlinesQuery,
  type FoundTask,
  type Org,
  orgsQuery,
  type Project,
  searchQuery,
  useWork,
} from '../api'
import { Due, Problem, ProgressBar } from './bits'

function TaskRows({ tasks }: { tasks: FoundTask[] }) {
  return (
    <ul className="card divide-y divide-stone-200 dark:divide-stone-800">
      {tasks.map((task) => (
        <li key={task.id}>
          <Link
            to="/tasks/$id"
            params={{ id: String(task.id) }}
            className="flex flex-wrap items-baseline justify-between gap-x-4 px-4 py-2 hover:bg-stone-100 dark:hover:bg-stone-800"
          >
            <span className={task.done ? 'line-through' : ''}>
              <span className="muted text-sm">#{task.id}</span> {task.title}
            </span>
            <span className="muted flex gap-3 text-sm">
              <span>
                {task.org} / {task.project}
              </span>
              {task.due_on && <Due date={task.due_on} late={task.late} />}
            </span>
          </Link>
        </li>
      ))}
    </ul>
  )
}

export function Search() {
  const [text, setText] = useState('')
  const q = useDeferredValue(text.trim())
  const { data: tasks, error } = useQuery(searchQuery(q))
  return (
    <section>
      <label className="flex flex-col gap-1">
        <span className="sr-only">Find a task</span>
        <input
          type="search"
          className="field"
          placeholder="Find a task: number or words"
          maxLength={200}
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
      </label>
      <div className="mt-2" aria-live="polite">
        <Problem error={error} />
        {q && tasks?.length === 0 && <p className="muted">Nothing found.</p>}
        {q && !!tasks?.length && <TaskRows tasks={tasks} />}
      </div>
    </section>
  )
}

export function Deadlines() {
  const { data: tasks, error } = useQuery(deadlinesQuery)
  return (
    <section>
      <h2 className="mb-3 text-lg font-semibold">Deadlines</h2>
      <Problem error={error} />
      {tasks?.length === 0 && <p className="card muted p-4">No open task has a deadline.</p>}
      {!!tasks?.length && <TaskRows tasks={tasks} />}
    </section>
  )
}

function ProjectRow({ project, all, depth }: { project: Project; all: Project[]; depth: number }) {
  return (
    <>
      <li
        className="grid items-center gap-x-6 gap-y-1 py-2 sm:grid-cols-2"
        style={{ paddingInlineStart: `${depth * 1.25}rem` }}
      >
        <Link
          to="/projects/$id"
          params={{ id: String(project.id) }}
          className="font-medium underline-offset-4 hover:underline"
        >
          {project.name}
        </Link>
        <ProgressBar progress={project.progress} label={project.name} />
      </li>
      {all
        .filter((child) => child.parent_id === project.id)
        .map((child) => (
          <ProjectRow key={child.id} project={child} all={all} depth={depth + 1} />
        ))}
    </>
  )
}

export function OrgProjects({ org }: { org: Org }) {
  const create = useWork((name: string) => api(`/orgs/${org.id}/projects`, 'POST', { name }))
  const ids = new Set(org.projects.map((project) => project.id))
  // A project whose parent is archived still has to show up somewhere.
  const top = org.projects.filter((project) => !ids.has(project.parent_id ?? -1))
  return (
    <>
      {org.objectives.length > 0 && (
        <>
          <h4 className="muted mt-3 text-sm font-medium">Objectives</h4>
          <ul>
            {org.objectives.map((goal) => (
              <li key={goal.id} className="grid items-center gap-x-6 gap-y-1 py-2 sm:grid-cols-2">
                <Link
                  to="/tasks/$id"
                  params={{ id: String(goal.id) }}
                  className={`font-medium underline-offset-4 hover:underline ${goal.done ? 'line-through' : ''}`}
                >
                  {goal.title}
                </Link>
                <ProgressBar progress={goal.progress} label={goal.title} />
              </li>
            ))}
          </ul>
          <h4 className="muted mt-3 text-sm font-medium">Projects</h4>
        </>
      )}
      {top.length === 0 && <p className="muted py-2">No projects yet.</p>}
      <ul>
        {top.map((project) => (
          <ProjectRow key={project.id} project={project} all={org.projects} depth={0} />
        ))}
      </ul>
      {org.role === 'admin' && (
        <details className="mt-2">
          <summary className="muted cursor-pointer text-sm">Add a project</summary>
          <form
            className="mt-2 flex gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              const form = event.currentTarget
              create.mutate(String(new FormData(form).get('name')), {
                onSuccess: () => form.reset(),
              })
            }}
          >
            <input
              className="field"
              name="name"
              aria-label={`New project in ${org.name}`}
              maxLength={100}
              required
            />
            <button className="button" disabled={create.isPending}>
              Add
            </button>
          </form>
          <Problem error={create.error} />
        </details>
      )}
    </>
  )
}

function NewOrg() {
  const navigate = useNavigate()
  const create = useWork((name: string) => api<{ id: number }>('/orgs', 'POST', { name }))
  return (
    <details>
      <summary className="muted cursor-pointer text-sm">New organization</summary>
      <form
        className="mt-2 flex gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          create.mutate(String(new FormData(event.currentTarget).get('name')), {
            onSuccess: ({ id }) => navigate({ to: '/orgs/$id', params: { id: String(id) } }),
          })
        }}
      >
        <input
          className="field"
          name="name"
          aria-label="Name of the new organization"
          maxLength={100}
          required
        />
        <button className="button" disabled={create.isPending}>
          Create
        </button>
      </form>
      <Problem error={create.error} />
    </details>
  )
}

export function Projects() {
  const { data: orgs, error } = useQuery(orgsQuery)
  return (
    <section>
      <h2 className="mb-3 text-lg font-semibold">Projects</h2>
      <Problem error={error} />
      {orgs?.length === 0 && (
        <p className="card muted p-4">
          You are not in an organization yet. Create one, or ask someone for an invite link.
        </p>
      )}
      <div className="flex flex-col gap-4">
        {orgs?.map((org) => (
          <section key={org.id} className="card p-4">
            <div className="flex flex-wrap items-baseline justify-between gap-x-4">
              <h3 className="text-lg font-semibold">{org.name}</h3>
              <Link
                to="/orgs/$id"
                params={{ id: String(org.id) }}
                aria-label={`People and settings of ${org.name}`}
                className="muted text-sm underline-offset-4 hover:underline"
              >
                People and settings
              </Link>
            </div>
            <OrgProjects org={org} />
          </section>
        ))}
        <NewOrg />
      </div>
    </section>
  )
}
