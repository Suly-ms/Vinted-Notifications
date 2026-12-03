import { reactive } from 'vue'
import type { Status } from './types'

export interface Toast {
  id: number
  status: Status
  message: string
}

let nextId = 1
export const toasts = reactive<Toast[]>([])

export function dismiss(id: number) {
  const index = toasts.findIndex((t) => t.id === id)
  if (index !== -1) toasts.splice(index, 1)
}

/** Shows a message for a few seconds (errors stay longer). Text only: never rendered as HTML. */
export function notify(message: string, status: Status = 'success') {
  const id = nextId++
  toasts.push({ id, status, message })
  setTimeout(() => dismiss(id), status === 'error' ? 8000 : 5000)
}
