import router from '@/router'
import { session, setSession } from './session'
import type { Reply } from './types'

/** A request the server refused: ``reply`` holds its message and, for invalid forms, every problem found. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly reply: Reply,
  ) {
    super(reply.message)
  }
}

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (method !== 'GET') headers['X-CSRF-Token'] = session.csrfToken
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const response = await fetch(url, {
    method,
    headers,
    credentials: 'same-origin',
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  let data: unknown = null
  try {
    data = await response.json()
  } catch {
    data = { status: 'error', message: `The server answered ${response.status}.` }
  }
  if (response.status === 401 && url !== '/api/login') {
    setSession(null, session.csrfToken)
    const current = router.currentRoute.value
    if (current.name !== 'login') {
      await router.push({ name: 'login', query: { next: current.fullPath } })
    }
  }
  if (!response.ok) {
    const reply = data as Reply
    throw new ApiError(response.status, {
      status: reply?.status ?? 'error',
      message: reply?.message ?? `The server answered ${response.status}.`,
      errors: reply?.errors,
    })
  }
  return data as T
}

export const api = {
  get: <T>(url: string) => request<T>('GET', url),
  post: <T = Reply>(url: string, body?: unknown) => request<T>('POST', url, body ?? {}),
  put: <T = Reply>(url: string, body?: unknown) => request<T>('PUT', url, body ?? {}),
  delete: <T = Reply>(url: string) => request<T>('DELETE', url),
}

/** The message to show for any failure (network errors included). */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  return 'Could not reach the server.'
}
