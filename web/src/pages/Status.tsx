import { useQuery } from '@tanstack/react-query'
import { useParams } from '@tanstack/react-router'
import { useEffect } from 'react'
import { statusQuery } from '../api'
import { STATES } from '../states'

/** For a spare screen: the current state of one organization, readable from across the room. */
export function Status() {
  const { address } = useParams({ from: '/status/$address' })
  const { data, error } = useQuery(statusQuery(address))
  const state = data && STATES[data.state]
  const title = state && !error ? `${state.label} - ${data.org}` : 'Project board'
  useEffect(() => {
    document.title = title
  }, [title])
  return (
    <main className="flex min-h-dvh flex-col items-center justify-center gap-8 p-6 text-center">
      {state && (
        <>
          <span
            aria-hidden
            className={`size-48 rounded-full border border-stone-500 ${error ? 'opacity-30' : ''}`}
            style={{ background: state.color }}
          />
          <h1 role="status" className="text-5xl font-semibold sm:text-7xl">
            {state.label}
          </h1>
          <p className="muted text-2xl">{data.org}</p>
        </>
      )}
      {error && (
        <p role="alert" className="error">
          {error.message} {state && 'What you see may be old.'}
        </p>
      )}
    </main>
  )
}
