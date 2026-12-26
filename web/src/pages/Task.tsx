import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { getRouteApi, Link, useNavigate } from '@tanstack/react-router'
import { useState } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api, type Task as TaskData, type TaskChange, taskQuery, useWork } from '../api'
import { PRIORITIES, Problem } from '../components/bits'
import { day } from '../time'

const route = getRouteApi('/signed-in/tasks/$id')

const Text = ({ children }: { children: string }) => (
  <div className="prose">
    <Markdown remarkPlugins={[remarkGfm]}>{children}</Markdown>
  </div>
)

function Words({
  task,
  onSave,
}: {
  task: TaskData
  onSave: (change: TaskChange) => Promise<unknown>
}) {
  const [editing, setEditing] = useState(false)
  if (!editing)
    return (
      <div>
        <h1 className="text-2xl font-semibold break-words">{task.card.title}</h1>
        <div className="mt-3">
          {task.description ? (
            <Text>{task.description}</Text>
          ) : (
            <p className="muted">No description.</p>
          )}
        </div>
        {task.role !== 'read' && (
          <button className="mt-3 text-sm underline" onClick={() => setEditing(true)}>
            Edit title and description
          </button>
        )}
      </div>
    )
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault()
        const form = new FormData(event.currentTarget)
        onSave({
          title: String(form.get('title')),
          description: String(form.get('description')),
        }).then(
          () => setEditing(false),
          () => undefined, // the page shows the error, and the text stays in the form
        )
      }}
    >
      <label className="flex flex-col gap-1">
        Title
        <input
          className="field"
          name="title"
          defaultValue={task.card.title}
          maxLength={500}
          required
        />
      </label>
      <label className="flex flex-col gap-1">
        Description (Markdown)
        <textarea
          className="field min-h-48 font-mono text-sm"
          name="description"
          defaultValue={task.description}
          maxLength={50_000}
        />
      </label>
      <p className="flex gap-3">
        <button className="button">Save</button>
        <button type="button" onClick={() => setEditing(false)}>
          Cancel
        </button>
      </p>
    </form>
  )
}

function Fields({
  task,
  onChange,
  onMove,
}: {
  task: TaskData
  onChange: (change: TaskChange) => void
  onMove: (status: number) => void
}) {
  const { card } = task
  const labels = card.labels.join(', ')
  return (
    <fieldset
      disabled={task.role === 'read'}
      className="card grid gap-3 p-4 sm:grid-cols-2 lg:grid-cols-1"
    >
      <legend className="sr-only">Details</legend>
      <label className="flex flex-col gap-1 text-sm">
        Status
        <select
          className="field"
          value={card.status_id}
          onChange={(event) => onMove(Number(event.target.value))}
        >
          {task.statuses.map((status) => (
            <option key={status.id} value={status.id}>
              {status.name}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1 text-sm">
        <span className={card.late ? 'error font-semibold' : ''}>
          {card.late ? 'Deadline (late)' : 'Deadline'}
        </span>
        <input
          key={card.due_on}
          type="date"
          className="field"
          defaultValue={card.due_on ?? ''}
          // On leaving the field: typing a year would otherwise save the year 2, 20 and 202 first.
          onBlur={(event) => {
            const due = event.target.value || null
            if (due !== card.due_on && event.target.validity.valid) onChange({ due_on: due })
          }}
        />
      </label>
      <label className="flex flex-col gap-1 text-sm">
        Priority
        <select
          className="field"
          value={card.priority}
          onChange={(event) => onChange({ priority: Number(event.target.value) })}
        >
          {PRIORITIES.map((name, value) => (
            <option key={name} value={value}>
              {name}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1 text-sm">
        Assigned to
        <select
          className="field"
          value={card.assignee?.username ?? ''}
          onChange={(event) => onChange({ assignee: event.target.value || null })}
        >
          <option value="">Nobody</option>
          {task.members.map((person) => (
            <option key={person.username} value={person.username}>
              {person.name}
            </option>
          ))}
        </select>
      </label>
      <label className="flex flex-col gap-1 text-sm">
        Labels, with commas between
        <input
          key={labels}
          className="field"
          list="labels"
          defaultValue={labels}
          onBlur={(event) => {
            const names = event.target.value
              .split(',')
              .map((name) => name.trim())
              .filter(Boolean)
            if (names.join(', ') !== labels) onChange({ labels: names })
          }}
        />
        <datalist id="labels">
          {task.labels.map((name) => (
            <option key={name} value={name} />
          ))}
        </datalist>
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={card.is_objective}
          onChange={(event) => onChange({ is_objective: event.target.checked })}
        />
        Objective: progress counts its subtasks
      </label>
    </fieldset>
  )
}

function Subtasks({ task }: { task: TaskData }) {
  const add = useWork((title: string) =>
    api(`/projects/${task.project_id}/tasks`, 'POST', { title, parent_id: task.card.id }),
  )
  if (task.role === 'read' && !task.subtasks.length) return null
  return (
    <section>
      <h2 className="mb-2 font-semibold">
        Subtasks{' '}
        {task.card.subtasks > 0 && (
          <span className="muted font-normal">
            {task.card.subtasks_done} of {task.card.subtasks} done
          </span>
        )}
      </h2>
      <ul className="mb-2">
        {task.subtasks.map((subtask) => (
          <li key={subtask.id} className="py-1">
            <Link
              to="/tasks/$id"
              params={{ id: String(subtask.id) }}
              className={`underline-offset-4 hover:underline ${subtask.done ? 'muted line-through' : ''}`}
            >
              <span className="muted text-sm">#{subtask.id}</span> {subtask.title}
            </Link>
          </li>
        ))}
      </ul>
      {task.role !== 'read' && (
        <form
          onSubmit={(event) => {
            event.preventDefault()
            const form = event.currentTarget
            add.mutate(String(new FormData(form).get('title')), { onSuccess: () => form.reset() })
          }}
        >
          <input
            className="field text-sm"
            name="title"
            placeholder="Add a subtask"
            aria-label="Add a subtask"
            maxLength={500}
            required
            disabled={add.isPending}
          />
        </form>
      )}
      <Problem error={add.error} />
    </section>
  )
}

function Comments({ task }: { task: TaskData }) {
  const add = useWork((body: string) => api(`/tasks/${task.card.id}/comments`, 'POST', { body }))
  return (
    <section>
      <h2 className="mb-2 font-semibold">Comments</h2>
      {task.comments.length === 0 && <p className="muted mb-2">None yet.</p>}
      <ul className="flex flex-col gap-3">
        {task.comments.map((comment) => (
          <li key={comment.id} className="card p-3">
            <p className="muted text-sm">
              {comment.author}
              {comment.via && ` (Claude, ${comment.via})`} · {day(comment.created_at)}
            </p>
            <Text>{comment.body}</Text>
          </li>
        ))}
      </ul>
      {task.role !== 'read' && (
        <form
          className="mt-3 flex flex-col items-start gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            const form = event.currentTarget
            add.mutate(String(new FormData(form).get('body')), { onSuccess: () => form.reset() })
          }}
        >
          <textarea
            className="field min-h-20"
            name="body"
            aria-label="Add a comment"
            placeholder="Add a comment"
            maxLength={20_000}
            required
          />
          <Problem error={add.error} />
          <button className="button" disabled={add.isPending}>
            Comment
          </button>
        </form>
      )}
    </section>
  )
}

export function Task() {
  const id = Number(route.useParams().id)
  const navigate = useNavigate()
  const { data: task, error } = useQuery(taskQuery(id))
  const change = useWork((body: TaskChange) => api(`/tasks/${id}`, 'PATCH', body))
  const move = useWork((status_id: number) => api(`/tasks/${id}/move`, 'POST', { status_id }))
  const queryClient = useQueryClient()
  // Not useWork: that would load the deleted task again before this page is gone.
  const remove = useMutation({
    mutationFn: () => api(`/tasks/${id}`, 'DELETE'),
    onSuccess: async () => {
      if (task) await navigate({ to: '/projects/$id', params: { id: String(task.project_id) } })
      queryClient.removeQueries(taskQuery(id))
      await queryClient.invalidateQueries({ queryKey: ['work'] })
    },
  })
  if (!task) return error ? <Problem error={error} /> : <p className="muted">Loading…</p>

  return (
    <div className="flex flex-col gap-4">
      <p className="muted text-sm">
        {task.org} /{' '}
        <Link to="/projects/$id" params={{ id: String(task.project_id) }} className="underline">
          {task.project}
        </Link>{' '}
        / #{id}
        {task.card.parent && (
          <>
            {' '}
            · part of{' '}
            <Link
              to="/tasks/$id"
              params={{ id: String(task.card.parent.id) }}
              className="underline"
            >
              {task.card.parent.title}
            </Link>
          </>
        )}
      </p>
      <Problem error={change.error ?? move.error ?? remove.error ?? error} />
      <div className="grid gap-6 lg:grid-cols-[1fr_18rem]">
        <div className="flex min-w-0 flex-col gap-8">
          <Words key={id} task={task} onSave={change.mutateAsync} />
          <Subtasks task={task} />
          <Comments key={`comments-${id}`} task={task} />
        </div>
        <div className="flex flex-col gap-3">
          <Fields key={id} task={task} onChange={change.mutate} onMove={move.mutate} />
          <p className="muted text-sm">
            Added {day(task.created_at)}
            {task.created_by && ` by ${task.created_by}`}
            {task.done_at && `, finished ${day(task.done_at)}`}
          </p>
          {task.role !== 'read' && (
            <button
              className="error self-start text-sm underline"
              disabled={remove.isPending}
              onClick={() => {
                if (confirm(`Delete "${task.card.title}" for good? There is no undo.`))
                  remove.mutate()
              }}
            >
              Delete this task
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
