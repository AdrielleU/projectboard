import type { Role } from './api'

/** What each role may do, in the words the page uses. */
export const ROLES: Record<Role, string> = {
  read: 'Can look',
  write: 'Can work on tasks',
  admin: 'Admin',
}

// Kept in memory only, while someone with an invite link signs in first.
let waiting = ''

export const inviteLink = (token: string) => `${location.origin}/join#${token}`

export const signInFirst = (token: string) => {
  waiting = token
}

/** The invite that is open: from the link, or from before the sign-in. */
export const inviteToken = () => location.hash.slice(1) || waiting

export const afterSignIn = () => (waiting ? '/join' : '/')

export const inviteDone = () => {
  waiting = ''
}
