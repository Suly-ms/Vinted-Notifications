<script setup lang="ts">
import { ref } from 'vue'
import ConfirmModal from '@/components/ConfirmModal.vue'
import LoadState from '@/components/LoadState.vue'
import PageHeader from '@/components/PageHeader.vue'
import SectionCard from '@/components/SectionCard.vue'
import { api, errorMessage } from '@/lib/api'
import { notify } from '@/lib/toast'
import type { Reply } from '@/lib/types'
import { useLoader } from '@/lib/useLoader'

const { data, error, loading, reload } = useLoader(() => api.get<{ countries: string[] }>('/api/allowlist'))
const country = ref('')
const busy = ref(false)
const confirmClear = ref(false)

async function run(action: () => Promise<Reply>) {
  busy.value = true
  try {
    const reply = await action()
    notify(reply.message, reply.status)
    await reload()
    return true
  } catch (e) {
    notify(errorMessage(e), 'error')
    return false
  } finally {
    busy.value = false
  }
}

async function add() {
  if (await run(() => api.post('/api/allowlist', { country: country.value }))) country.value = ''
}
const remove = (code: string) => run(() => api.delete(`/api/allowlist/${encodeURIComponent(code)}`))
async function clear() {
  await run(() => api.delete('/api/allowlist'))
  confirmClear.value = false
}

const EXAMPLES = [
  ['FR', 'France'],
  ['DE', 'Germany'],
  ['ES', 'Spain'],
  ['IT', 'Italy'],
  ['GB', 'United Kingdom'],
]
</script>

<template>
  <PageHeader
    title="Country allowlist"
    icon="bi-globe2"
    subtitle="Keep only listings from sellers in these countries. Empty: every country is kept."
  />

  <div class="grid gap-6 lg:grid-cols-3">
    <div class="space-y-6 lg:col-span-2">
      <SectionCard title="Add a country" icon="bi-plus-circle">
        <form class="flex flex-wrap items-end gap-3" @submit.prevent="add">
          <fieldset class="fieldset flex-1">
            <legend class="fieldset-legend">Country code (2 letters)</legend>
            <input
              v-model="country"
              type="text"
              class="input w-full uppercase"
              placeholder="FR"
              maxlength="2"
              pattern="[A-Za-z]{2}"
              required
            />
          </fieldset>
          <button type="submit" class="btn btn-primary" :disabled="busy"><i class="bi bi-plus-lg"></i> Add</button>
        </form>
      </SectionCard>

      <LoadState :loading="loading && !data" :error="error" @retry="reload" />
      <SectionCard v-if="data" title="Current allowlist" icon="bi-list-check">
        <template v-if="data.countries.length" #actions>
          <button type="button" class="btn btn-error btn-outline btn-sm" @click="confirmClear = true">
            <i class="bi bi-trash"></i> Clear
          </button>
        </template>
        <div v-if="data.countries.length" class="flex flex-wrap gap-2">
          <span v-for="code in data.countries" :key="code" class="badge badge-lg badge-primary gap-1">
            {{ code }}
            <button type="button" class="cursor-pointer opacity-70 hover:opacity-100" :aria-label="`Remove ${code}`" :disabled="busy" @click="remove(code)">
              <i class="bi bi-x-circle-fill"></i>
            </button>
          </span>
        </div>
        <div v-else role="alert" class="alert alert-info alert-soft">
          <i class="bi bi-info-circle"></i> No countries in the allowlist: listings from every country are kept.
        </div>
      </SectionCard>
    </div>

    <SectionCard title="About" icon="bi-info-circle">
      <p class="text-sm">The allowlist filters listings on the seller's country. It applies to all your searches.</p>
      <p class="mt-2 text-sm">Codes are 2-letter ISO codes, for example:</p>
      <ul class="mt-2 space-y-1 text-sm">
        <li v-for="[code, name] in EXAMPLES" :key="code"><span class="badge badge-ghost badge-sm">{{ code }}</span> {{ name }}</li>
      </ul>
    </SectionCard>
  </div>

  <ConfirmModal v-model="confirmClear" title="Clear the allowlist?" confirm-label="Clear" :busy="busy" @confirm="clear">
    Listings from every country will be kept again.
  </ConfirmModal>
</template>
