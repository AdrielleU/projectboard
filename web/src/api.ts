import { queryOptions, useMutation, useQueryClient } from '@tanstack/react-query'

export type User = { username: string; name: string; is_admin: boolean; mfa_ready: boolean }
export type SessionState = 'attention' | 'working' | 'done' | 'idle'
export type Light = SessionState | 'alert' | 'approval' | 'deadline'
export type Session = {
  session_id: string
  project: string
  host: string
  state: SessionState
  state_since: string
  last_seen_at: string
}
export type Lamp = { enabled: boolean; connected: boolean; showing: Light | null; state: Light }
export type Notice = {
  id: number
  source: string
  kind: 'approval' | 'alert'
  title: string
  link: string | null
  urgent: boolean
  opened_at: string
}
/** A change to an organization that Claude asked for. */
export type Approval = { id: number; text: string; asked_by: string }
export type NotifyEvent = 'approval' | 'alert' | 'deadline' | 'session'
export type Notify = {
  email: string | null
  email_ready: boolean
  email_events: NotifyEvent[]
  push_key: string | null
  push_events: NotifyEvent[]
  devices: { id: number; name: string; created_at: string }[]
}
export type TestResult = { to: string; problem: string }
export type Purpose = 'sessions' | 'notices' | 'tasks'
export type Key = {
  id: number
  name: string
  purpose: Purpose
  created_at: string
  expires_at: string
  last_used_at: string | null
  ending: boolean
}
export type NewKey = Key & { key: string }

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message)
  }
}

export async function api<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  timeout = 10_000,
): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method,
      signal: AbortSignal.timeout(timeout),
      ...(body === undefined
        ? {}
        : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    })
  } catch {
    throw new ApiError(0, "Can't reach the board. Check your connection.")
  }
  if (!response.ok) {
    const problem = (await response.json().catch(() => null)) as { detail?: unknown } | null
    const detail = problem?.detail
    throw new ApiError(
      response.status,
      typeof detail === 'string' ? detail : `Something went wrong (error ${response.status})`,
    )
  }
  return (response.status === 204 ? undefined : await response.json()) as T
}

const LIVE = 3_000 // milliseconds between checks while the page is visible

export const meQuery = queryOptions({
  queryKey: ['me'],
  queryFn: () => api<User>('/me'),
  staleTime: 60_000,
})
export const sessionsQuery = queryOptions({
  queryKey: ['sessions'],
  queryFn: () => api<Session[]>('/sessions'),
  refetchInterval: LIVE,
})
export const noticesQuery = queryOptions({
  queryKey: ['notices'],
  queryFn: () => api<Notice[]>('/notices'),
  refetchInterval: LIVE,
})
export const lampQuery = queryOptions({
  queryKey: ['lamp'],
  queryFn: () => api<Lamp>('/lamp'),
  refetchInterval: LIVE,
})
export const statusQuery = (address: string) =>
  queryOptions({
    queryKey: ['status', address],
    queryFn: () => api<{ org: string; state: Light }>(`/status/${encodeURIComponent(address)}`),
    refetchInterval: LIVE,
  })
export const mfaQuery = queryOptions({
  queryKey: ['mfa'],
  queryFn: () => api<{ recovery_codes_left: number }>('/mfa'),
})
export const notifyQuery = queryOptions({
  queryKey: ['notify'],
  queryFn: () => api<Notify>('/notify'),
})
export const keysQuery = queryOptions({ queryKey: ['keys'], queryFn: () => api<Key[]>('/keys') })

// ---- boards ----
export type Role = 'read' | 'write' | 'admin'
export type Progress = { total: number; done: number; late: number; next_due: string | null }
export type TaskRef = { id: number; title: string; done: boolean }
export type Project = { id: number; parent_id: number | null; name: string; progress: Progress }
export type Objective = TaskRef & { progress: Progress }
export type Org = {
  id: number
  name: string
  role: Role
  projects: Project[]
  objectives: Objective[]
}
export type Member = { username: string; name: string; role: Role }
export type Invite = { id: number; role: Role; invited_by: string; expires_at: string }
export type OrgPeople = {
  id: number
  name: string
  role: Role
  members: Member[]
  invites: Invite[]
}
export type OrgStatus = {
  allowed: boolean
  page: { address: string; shows: string; state: Light } | null
}
export type InviteFor = { org: string; role: Role; invited_by: string }
export type FoundTask = TaskRef & {
  project: string
  org: string
  due_on: string | null
  late: boolean
}
export type Person = { username: string; name: string }
export type Card = {
  id: number
  status_id: number
  title: string
  is_objective: boolean
  priority: number
  due_on: string | null
  late: boolean
  assignee: Person | null
  labels: string[]
  parent: TaskRef | null
  subtasks: number
  subtasks_done: number
  comments: number
}
export type Status = { id: number; name: string; is_done: boolean }
export type Board = {
  id: number
  org: string
  name: string
  path: string[]
  description: string
  role: Role
  progress: Progress
  statuses: Status[]
  cards: Card[]
  members: Person[]
  labels: string[]
}
export type Comment = {
  id: number
  author: string
  via: string | null // the key's name, when Claude wrote it
  body: string
  created_at: string
}
export type Task = {
  card: Card
  description: string
  project_id: number
  project: string
  org: string
  role: Role
  created_by: string | null
  created_at: string
  updated_at: string
  done_at: string | null
  statuses: Status[]
  subtasks: TaskRef[]
  comments: Comment[]
  members: Person[]
  labels: string[]
}
export type TaskChange = Partial<{
  title: string
  description: string
  is_objective: boolean
  priority: number
  due_on: string | null
  assignee: string | null
  labels: string[]
}>

const SHARED = 15_000 // the other person's changes show up within this time

export const orgsQuery = queryOptions({
  queryKey: ['work', 'orgs'],
  queryFn: () => api<Org[]>('/orgs'),
  refetchInterval: SHARED,
})
export const orgQuery = (id: number) =>
  queryOptions({
    queryKey: ['work', 'org', id],
    queryFn: () => api<OrgPeople>(`/orgs/${id}`),
    refetchInterval: SHARED,
  })
export const orgStatusQuery = (id: number) =>
  queryOptions({
    queryKey: ['work', 'org-status', id],
    queryFn: () => api<OrgStatus>(`/orgs/${id}/status`),
    refetchInterval: LIVE,
  })
export const approvalsQuery = queryOptions({
  queryKey: ['work', 'approvals'],
  queryFn: () => api<Approval[]>('/approvals'),
  refetchInterval: LIVE,
})
export const deadlinesQuery = queryOptions({
  queryKey: ['work', 'deadlines'],
  queryFn: () => api<FoundTask[]>('/deadlines'),
  refetchInterval: SHARED,
})
export const searchQuery = (q: string) =>
  queryOptions({
    queryKey: ['work', 'search', q],
    queryFn: () => api<FoundTask[]>(`/search?q=${encodeURIComponent(q)}`),
    enabled: q !== '',
  })
export const boardQuery = (id: number) =>
  queryOptions({
    queryKey: ['work', 'board', id],
    queryFn: () => api<Board>(`/projects/${id}`),
    refetchInterval: SHARED,
  })
export const taskQuery = (id: number) =>
  queryOptions({
    queryKey: ['work', 'task', id],
    queryFn: () => api<Task>(`/tasks/${id}`),
    refetchInterval: SHARED,
  })

/** A change to tasks or projects: afterwards everything that shows them is loaded again. */
export function useWork<Input, Output = unknown>(send: (input: Input) => Promise<Output>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: send,
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['work'] }),
  })
}
