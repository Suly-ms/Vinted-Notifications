<script setup lang="ts">
import { onMounted, ref } from 'vue'
import FormErrors from '@/components/FormErrors.vue'
import LoadState from '@/components/LoadState.vue'
import PageHeader from '@/components/PageHeader.vue'
import SectionCard from '@/components/SectionCard.vue'
import { api } from '@/lib/api'
import { useSubmit } from '@/lib/submit'
import type { Reply, SystemConfig } from '@/lib/types'
import { useLoader } from '@/lib/useLoader'

const form = ref<SystemConfig | null>(null)
const { error, loading, reload } = useLoader(async () => {
  form.value = await api.get<SystemConfig>('/api/config')
  return form.value
})

const saving = useSubmit()
async function save() {
  const reply = await saving.submit(() => api.put<Reply & { config: SystemConfig }>('/api/config', form.value))
  if (reply) form.value = reply.config
}

// The ntfy sender (one process for every account).
const running = ref<boolean | null>(null)
const sender = useSubmit()
async function loadSender() {
  try {
    running.value = (await api.get<{ running: boolean }>('/api/system/ntfy')).running
  } catch {
    running.value = null
  }
}
async function setSender(value: boolean) {
  const reply = await sender.submit(() => api.put<Reply & { running: boolean }>('/api/system/ntfy', { running: value }))
  if (reply) running.value = reply.running
  else await loadSender()
}
onMounted(loadSender)
</script>

<template>
  <PageHeader title="System" icon="bi-gear" subtitle="Settings shared by every account. Personal settings are in each account's My settings." />

  <SectionCard title="ntfy sender (all accounts)" icon="bi-toggles" class="mb-6">
    <div class="flex flex-wrap items-center justify-between gap-4">
      <div class="flex items-center gap-3">
        <span class="status" :class="running === null ? 'status-neutral' : running ? 'status-success animate-pulse' : 'status-error'"></span>
        <span class="font-medium">{{ running === null ? 'Unknown' : running ? 'Running' : 'Stopped' }}</span>
      </div>
      <div class="flex gap-2">
        <button v-if="!running" type="button" class="btn btn-success btn-sm" :disabled="sender.busy.value" @click="setSender(true)">
          <i class="bi bi-play-fill"></i> Start
        </button>
        <button v-if="running !== false" type="button" class="btn btn-error btn-sm" :disabled="sender.busy.value" @click="setSender(false)">
          <i class="bi bi-stop-fill"></i> Stop
        </button>
      </div>
    </div>
  </SectionCard>

  <LoadState :loading="loading && !form" :error="error" @retry="reload" />
  <form v-if="form" class="space-y-6" @submit.prevent="save">
    <SectionCard title="Scraping" icon="bi-gear-fill">
      <div class="grid gap-x-6 md:grid-cols-2">
        <fieldset class="fieldset">
          <legend class="fieldset-legend">Items per query</legend>
          <input v-model="form.items_per_query" type="number" min="1" max="96" class="input w-full" />
          <p class="label">Maximum number of items fetched per search</p>
        </fieldset>
        <fieldset class="fieldset">
          <legend class="fieldset-legend">Refresh delay (seconds)</legend>
          <input v-model="form.query_refresh_delay" type="number" min="10" max="86400" class="input w-full" />
          <p class="label">Delay between two scrapes of every account's searches</p>
        </fieldset>
      </div>
      <label class="mt-2 flex cursor-pointer items-center gap-3">
        <input v-model="form.ntfy_enabled" type="checkbox" class="toggle toggle-primary" />
        Start the ntfy sender automatically
      </label>
    </SectionCard>

    <SectionCard title="Proxies" icon="bi-shield-lock">
      <label class="mb-2 flex cursor-pointer items-center gap-3">
        <input v-model="form.check_proxies" type="checkbox" class="toggle toggle-primary" />
        <span>Check proxies <span class="text-sm text-base-content/60">— verify that each proxy works before using it</span></span>
      </label>
      <fieldset class="fieldset">
        <legend class="fieldset-legend">Proxy list</legend>
        <textarea v-model="form.proxy_list" class="textarea h-24 w-full font-mono text-sm"></textarea>
        <p class="label">Separated by semicolons (;). Format: http://ip:port or ip:port</p>
      </fieldset>
      <fieldset class="fieldset">
        <legend class="fieldset-legend">Proxy list link</legend>
        <input v-model="form.proxy_list_link" type="url" class="input w-full" placeholder="https://..." />
        <p class="label">URL to fetch proxies from (one proxy per line)</p>
      </fieldset>
    </SectionCard>

    <SectionCard title="Advanced" icon="bi-gear-wide-connected">
      <fieldset class="fieldset">
        <legend class="fieldset-legend">User agents (JSON array)</legend>
        <textarea v-model="form.user_agents" class="textarea h-32 w-full font-mono text-sm" spellcheck="false"></textarea>
      </fieldset>
      <fieldset class="fieldset">
        <legend class="fieldset-legend">Default headers (JSON object)</legend>
        <textarea v-model="form.default_headers" class="textarea h-24 w-full font-mono text-sm" spellcheck="false"></textarea>
      </fieldset>
    </SectionCard>

    <FormErrors :errors="saving.errors.value" />
    <div class="sticky bottom-4 z-10 flex justify-end">
      <button type="submit" class="btn btn-primary shadow-lg" :disabled="saving.busy.value">
        <span v-if="saving.busy.value" class="loading loading-spinner loading-sm"></span>
        <i v-else class="bi bi-floppy"></i> Save configuration
      </button>
    </div>
  </form>
</template>
