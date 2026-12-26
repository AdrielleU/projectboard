import type { Progress } from '../api'
import { dueDay } from '../time'

export const PRIORITIES = ['None', 'Low', 'Medium', 'High', 'Urgent', 'Do now']

export function Problem({ error }: { error: Error | null | undefined }) {
  return error ? (
    <p role="alert" className="error text-sm">
      {error.message}
    </p>
  ) : null
}

export function Due({ date, late }: { date: string; late: boolean }) {
  return (
    <span className={late ? 'error font-semibold' : ''}>
      {late ? 'Late: ' : 'Due '}
      {dueDay(date)}
    </span>
  )
}

export function ProgressBar({ progress, label }: { progress: Progress; label: string }) {
  const { total, done, late, next_due } = progress
  if (!total) return <p className="muted text-sm">No tasks</p>
  const share = (count: number) => ({ width: `${(100 * count) / total}%` })
  return (
    <div>
      <div
        role="progressbar"
        aria-label={`${label}: ${done} of ${total} done`}
        aria-valuenow={done}
        aria-valuemax={total}
        className="flex h-2 overflow-hidden rounded-full bg-stone-200 dark:bg-stone-700"
      >
        <span className="bg-emerald-600 dark:bg-emerald-500" style={share(done)} />
        <span className="bg-red-600 dark:bg-red-500" style={share(late)} />
      </div>
      <p className="muted mt-1 flex flex-wrap gap-x-3 text-sm">
        <span>
          {done} of {total} done
        </span>
        {late > 0 && <span className="error font-semibold">{late} late</span>}
        {next_due && <span>next: {dueDay(next_due)}</span>}
      </p>
    </div>
  )
}
