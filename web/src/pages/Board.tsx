import { useQuery } from '@tanstack/react-query'
import { getRouteApi, Link } from '@tanstack/react-router'
import { type DragEvent, useState } from 'react'
import { api, type Board as BoardData, boardQuery, type Card, type Status, useWork } from '../api'
import { Due, PRIORITIES, Problem, ProgressBar } from '../components/bits'

const route = getRouteApi('/signed-in/projects/$id')
const DRAG = 'application/x-projectboard-task'

function CardLink({ card }: { card: Card }) {
  const extras = [
    card.is_objective && 'Objective',
    card.priority > 0 && PRIORITIES[card.priority],
    card.subtasks > 0 && `${card.subtasks_done}/${card.subtasks} subtasks`,
    card.comments > 0 && `${card.comments} ${card.comments === 1 ? 'comment' : 'comments'}`,
    card.assignee?.name,
  ].filter(Boolean)
  return (
    <Link
      to="/tasks/$id"
      params={{ id: String(card.id) }}
      draggable={false}
      className="card block p-3 hover:border-stone-400 dark:hover:border-stone-600"
    >
      {card.parent && <p className="muted truncate text-xs">{card.parent.title}</p>}
      <p className="break-words">{card.title}</p>
      <p className="muted mt-1 flex flex-wrap gap-x-2 text-xs">
        <span>#{card.id}</span>
        {card.due_on && <Due date={card.due_on} late={card.late} />}
        {extras.map((extra) => (
          <span key={String(extra)}>{extra}</span>
        ))}
      </p>
      {card.labels.length > 0 && (
        <p className="mt-1 flex flex-wrap gap-1 text-xs">
          {card.labels.map((label) => (
            <span key={label} className="rounded bg-stone-200 px-1.5 py-0.5 dark:bg-stone-700">
              {label}
            </span>
          ))}
        </p>
      )}
    </Link>
  )
}

type Move = { id: number; status_id: number; before_id: number | null }

function Column({
  board,
  status,
  onMove,
}: {
  board: BoardData
  status: Status
  onMove: (move: Move) => void
}) {
  const [over, setOver] = useState<number | 'end' | null>(null)
  const create = useWork((title: string) =>
    api(`/projects/${board.id}/tasks`, 'POST', { title, status_id: status.id }),
  )
  const rename = useWork((name: string) => api(`/statuses/${status.id}`, 'PATCH', { name }))
  const remove = useWork(() => api(`/statuses/${status.id}`, 'DELETE'))
  const cards = board.cards.filter((card) => card.status_id === status.id)
  const canWrite = board.role !== 'read'
  const count = status.is_done ? board.progress.done : cards.length

  const target = (place: number | 'end') => ({
    onDragOver: (event: DragEvent) => {
      if (!canWrite || !event.dataTransfer.types.includes(DRAG)) return
      event.preventDefault()
      event.stopPropagation()
      setOver(status.is_done ? 'end' : place)
    },
    onDrop: (event: DragEvent) => {
      event.preventDefault()
      event.stopPropagation()
      setOver(null)
      const id = Number(event.dataTransfer.getData(DRAG))
      if (id && id !== place)
        onMove({ id, status_id: status.id, before_id: place === 'end' ? null : place })
    },
  })

  return (
    <section
      aria-label={status.name}
      className="flex w-72 shrink-0 flex-col gap-2 rounded-lg bg-stone-100 p-3 dark:bg-stone-900/60"
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(null)
      }}
      {...target('end')}
    >
      <h2 className="flex items-baseline gap-2 font-semibold">
        {status.name}
        <span className="muted text-sm font-normal">{count}</span>
      </h2>
      <ul className="flex flex-col gap-2">
        {cards.map((card) => (
          <li
            key={card.id}
            draggable={canWrite}
            onDragStart={(event) => {
              event.dataTransfer.setData(DRAG, String(card.id))
              event.dataTransfer.effectAllowed = 'move'
            }}
            className={over === card.id ? 'border-t-2 border-sky-600 pt-1' : ''}
            {...target(card.id)}
          >
            <CardLink card={card} />
          </li>
        ))}
      </ul>
      {over === 'end' && <div aria-hidden className="border-t-2 border-sky-600" />}
      {count > cards.length && (
        <p className="muted text-sm">
          The latest {cards.length} are shown. Use search on the first page for the others.
        </p>
      )}
      {canWrite && (
        <form
          onSubmit={(event) => {
            event.preventDefault()
            const form = event.currentTarget
            create.mutate(String(new FormData(form).get('title')), {
              onSuccess: () => form.reset(),
            })
          }}
        >
          <input
            className="field text-sm"
            name="title"
            placeholder="Add a task"
            aria-label={`Add a task to ${status.name}`}
            maxLength={500}
            required
            disabled={create.isPending}
          />
        </form>
      )}
      {board.role === 'admin' && (
        <p className="muted flex gap-3 text-xs">
          <button
            className="underline"
            onClick={() => {
              const name = prompt('Name of this column', status.name)?.trim()
              if (name) rename.mutate(name)
            }}
          >
            Rename
          </button>
          {!status.is_done && cards.length === 0 && (
            <button className="underline" onClick={() => remove.mutate(undefined)}>
              Remove
            </button>
          )}
        </p>
      )}
      <Problem error={create.error ?? rename.error ?? remove.error} />
    </section>
  )
}

export function Board() {
  const id = Number(route.useParams().id)
  const { data: board, error } = useQuery(boardQuery(id))
  const move = useWork(({ id: task, ...to }: Move) => api(`/tasks/${task}/move`, 'POST', to))
  const addColumn = useWork((name: string) => api(`/projects/${id}/statuses`, 'POST', { name }))
  if (!board) return error ? <Problem error={error} /> : <p className="muted">Loading…</p>

  return (
    <div className="flex flex-col gap-4">
      <div>
        <p className="muted text-sm">{[board.org, ...board.path].join(' / ')}</p>
        <h1 className="text-2xl font-semibold">{board.name}</h1>
        {board.description && <p className="muted">{board.description}</p>}
      </div>
      <div className="max-w-md">
        <ProgressBar progress={board.progress} label={board.name} />
      </div>
      <Problem error={move.error ?? addColumn.error ?? error} />
      <div className="flex items-start gap-4 overflow-x-auto pb-4">
        {board.statuses.map((status) => (
          <Column key={status.id} board={board} status={status} onMove={move.mutate} />
        ))}
        {board.role === 'admin' && (
          <button
            className="muted shrink-0 p-3 text-sm underline"
            onClick={() => {
              const name = prompt('Name of the new column')?.trim()
              if (name) addColumn.mutate(name)
            }}
          >
            Add a column
          </button>
        )}
      </div>
    </div>
  )
}
