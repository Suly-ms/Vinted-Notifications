<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import PageHeader from '@/components/PageHeader.vue'
import SectionCard from '@/components/SectionCard.vue'
import { api, errorMessage } from '@/lib/api'
import type { LogEntry } from '@/lib/types'

const PAGE = 100
const LEVELS = ['all', 'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']
const BADGE: Record<string, string> = {
  DEBUG: 'badge-ghost',
  INFO: 'badge-info',
  WARNING: 'badge-warning',
  ERROR: 'badge-error',
  CRITICAL: 'badge-error',
}
const ROW: Record<string, string> = { WARNING: 'bg-warning/10', ERROR: 'bg-error/10', CRITICAL: 'bg-error/20' }

const logs = ref<LogEntry[]>([])
const total = ref(0)
const level = ref('all')
const autoRefresh = ref(true)
const error = ref('')
const loading = ref(false)
let timer: ReturnType<typeof setInterval> | undefined

async function fetchLogs(append = false) {
  loading.value = true
  const offset = append ? logs.value.length : 0
  // Auto-refresh keeps the pages already loaded.
  const limit = append ? PAGE : Math.max(PAGE, logs.value.length)
  try {
    const data = await api.get<{ logs: LogEntry[]; total: number; error?: string }>(
      `/api/logs?offset=${offset}&limit=${limit}&level=${level.value}`,
    )
    logs.value = append ? [...logs.value, ...data.logs] : data.logs
    total.value = data.total
    error.value = data.error ?? ''
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    loading.value = false
  }
}

function schedule() {
  clearInterval(timer)
  if (autoRefresh.value) timer = setInterval(() => fetchLogs(), 5000)
}

watch(level, () => {
  logs.value = []
  fetchLogs()
})
watch(autoRefresh, schedule)
onMounted(() => {
  fetchLogs()
  schedule()
})
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <PageHeader title="Logs" icon="bi-journal-text" subtitle="logs/vinted.log, newest first.">
    <select v-model="level" class="select select-sm w-36" aria-label="Log level">
      <option v-for="name in LEVELS" :key="name" :value="name">{{ name === 'all' ? 'All levels' : name }}</option>
    </select>
    <label class="flex cursor-pointer items-center gap-2 text-sm">
      <input v-model="autoRefresh" type="checkbox" class="toggle toggle-primary toggle-sm" /> Auto-refresh
    </label>
    <button type="button" class="btn btn-sm btn-soft" :disabled="loading" @click="fetchLogs()">
      <i class="bi bi-arrow-clockwise" :class="{ 'animate-spin': loading }"></i> Refresh
    </button>
  </PageHeader>

  <div v-if="error" role="alert" class="alert alert-error mb-4"><i class="bi bi-x-circle-fill"></i> {{ error }}</div>

  <SectionCard title="Entries" icon="bi-list-columns" flush>
    <template #actions><span class="badge badge-ghost">{{ total }} entries</span></template>
    <div class="overflow-x-auto">
      <table class="table table-sm">
        <thead>
          <tr>
            <th class="w-44">Time</th>
            <th class="w-24">Level</th>
            <th class="w-40">Module</th>
            <th>Message</th>
          </tr>
        </thead>
        <tbody class="font-mono text-xs">
          <tr v-for="(entry, index) in logs" :key="`${entry.timestamp}-${index}`" :class="ROW[entry.level]">
            <td class="whitespace-nowrap">{{ entry.timestamp }}</td>
            <td><span class="badge badge-sm" :class="BADGE[entry.level] ?? 'badge-ghost'">{{ entry.level }}</span></td>
            <td class="whitespace-nowrap">{{ entry.module }}</td>
            <td class="break-all">{{ entry.message }}</td>
          </tr>
          <tr v-if="!logs.length && !loading">
            <td colspan="4" class="py-8 text-center font-sans text-base-content/60">No log entries found</td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="flex justify-center border-t border-base-300 p-3">
      <button type="button" class="btn btn-sm btn-ghost" :disabled="loading || logs.length >= total" @click="fetchLogs(true)">
        <i class="bi bi-arrow-down-circle"></i> Load more
      </button>
    </div>
  </SectionCard>
</template>
