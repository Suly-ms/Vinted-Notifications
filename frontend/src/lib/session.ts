import { reactive } from 'vue'
import type { SessionInfo, User, VersionInfo } from './types'

export const session = reactive<{
  loaded: boolean
  user: User | null
  csrfToken: string
  version: VersionInfo | null
}>({ loaded: false, user: null, csrfToken: '', version: null })

/** Who is logged in, and the CSRF token that every POST/PUT/DELETE must send. */
export async function loadSession(): Promise<void> {
  const response = await fetch('/api/session', { credentials: 'same-origin' })
  const data = (await response.json()) as SessionInfo
  session.user = data.user
  session.csrfToken = data.csrf_token
  session.version = data.version
  session.loaded = true
}

export function setSession(user: User | null, csrfToken: string) {
  session.user = user
  session.csrfToken = csrfToken
}
