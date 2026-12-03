import { ref } from 'vue'
import { ApiError, errorMessage } from './api'
import { notify } from './toast'
import type { Reply } from './types'

/**
 * Runs a request that changes something: ``busy`` while it runs, a toast with the server's message, and the list
 * of problems in ``errors`` when the server refuses an invalid form. Resolves to the reply, or null on failure.
 */
export function useSubmit() {
  const busy = ref(false)
  const errors = ref<string[]>([])

  async function submit<T extends Reply>(action: () => Promise<T>): Promise<T | null> {
    busy.value = true
    errors.value = []
    try {
      const reply = await action()
      notify(reply.message, reply.status)
      return reply
    } catch (e) {
      if (e instanceof ApiError && e.reply.errors?.length) errors.value = e.reply.errors
      notify(errorMessage(e), e instanceof ApiError && e.reply.status === 'warning' ? 'warning' : 'error')
      return null
    } finally {
      busy.value = false
    }
  }

  return { busy, errors, submit }
}
