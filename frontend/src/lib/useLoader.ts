import { onMounted, ref } from 'vue'
import { errorMessage } from './api'

/** Loads a view's data on mount: ``data`` once loaded, ``error`` if the request failed. */
export function useLoader<T>(load: () => Promise<T>) {
  const data = ref<T | null>(null)
  const error = ref('')
  const loading = ref(true)

  async function reload() {
    loading.value = true
    try {
      data.value = await load()
      error.value = ''
    } catch (e) {
      error.value = errorMessage(e)
    } finally {
      loading.value = false
    }
  }

  onMounted(reload)
  return { data, error, loading, reload }
}
