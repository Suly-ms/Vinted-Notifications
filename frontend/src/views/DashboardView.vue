<script setup lang="ts">
import { ref } from 'vue'
import ItemGallery from '@/components/ItemGallery.vue'
import ItemThumb from '@/components/ItemThumb.vue'
import LoadState from '@/components/LoadState.vue'
import PageHeader from '@/components/PageHeader.vue'
import SectionCard from '@/components/SectionCard.vue'
import { api, errorMessage } from '@/lib/api'
import { session } from '@/lib/session'
import { notify } from '@/lib/toast'
import type { Item, QuerySummary } from '@/lib/types'
import { useLoader } from '@/lib/useLoader'

interface Dashboard {
  stats: { total_items: number; total_queries: number; items_per_day: number; last_item: Item | null }
  queries: QuerySummary[]
  items: Item[]
  notifications_on: boolean
  ntfy_running: boolean
}

const { data, error, loading, reload } = useLoader(() => api.get<Dashboard>('/api/dashboard'))
const toggling = ref(false)

async function setNotifications(enabled: boolean) {
  if (!data.value) return
  toggling.value = true
  try {
    const reply = await api.put<{ message: string; enabled: boolean }>('/api/settings/notifications', { enabled })
    data.value.notifications_on = reply.enabled
    notify(reply.message)
  } catch (e) {
    notify(errorMessage(e), 'error')
  } finally {
    toggling.value = false
  }
}
</script>

<template>
  <PageHeader title="Dashboard" icon="bi-speedometer2" />
  <LoadState :loading="loading && !data" :error="error" @retry="reload" />

  <template v-if="data">
    <div class="stats stats-vertical mb-6 w-full border border-base-300 bg-base-100 shadow-sm md:stats-horizontal">
      <div class="stat">
        <div class="stat-figure text-3xl text-primary"><i class="bi bi-box-seam"></i></div>
        <div class="stat-title">Items found</div>
        <div class="stat-value text-primary">{{ data.stats.total_items }}</div>
        <div class="stat-desc">For your searches so far</div>
      </div>
      <div class="stat">
        <div class="stat-figure text-3xl text-success"><i class="bi bi-search"></i></div>
        <div class="stat-title">Active searches</div>
        <div class="stat-value text-success">{{ data.stats.total_queries }}</div>
        <div class="stat-desc"><RouterLink to="/queries" class="link link-hover">Manage searches</RouterLink></div>
      </div>
      <div class="stat">
        <div class="stat-figure text-3xl text-warning"><i class="bi bi-bar-chart-fill"></i></div>
        <div class="stat-title">Items per day</div>
        <div class="stat-value text-warning">{{ data.stats.items_per_day }}</div>
        <div class="stat-desc">Daily average</div>
      </div>
      <div class="stat">
        <div class="stat-title">Last item found</div>
        <template v-if="data.stats.last_item">
          <div class="mt-1 flex items-center gap-3">
            <ItemThumb :src="data.stats.last_item.photo_url" :alt="data.stats.last_item.title" />
            <div class="min-w-0">
              <a
                v-if="data.stats.last_item.url"
                :href="data.stats.last_item.url"
                target="_blank"
                rel="noopener noreferrer"
                class="link link-hover block max-w-44 truncate font-semibold"
                :title="data.stats.last_item.title"
              >{{ data.stats.last_item.title }}</a>
              <span v-else class="block max-w-44 truncate font-semibold">{{ data.stats.last_item.title }}</span>
              <span class="text-xs text-base-content/60">{{ data.stats.last_item.timestamp }}</span>
            </div>
          </div>
        </template>
        <div v-else class="stat-desc mt-2">No items found yet</div>
      </div>
    </div>

    <SectionCard title="Notifications" icon="bi-bell" class="mb-6">
      <div class="flex flex-wrap items-center justify-between gap-4">
        <div>
          <p class="font-semibold">My notifications</p>
          <p class="text-sm text-base-content/60">
            <span class="badge badge-sm" :class="data.notifications_on ? 'badge-success' : 'badge-ghost'">
              {{ data.notifications_on ? 'On' : 'Off' }}
            </span>
            <template v-if="!data.ntfy_running">
              · the ntfy sender is stopped
              <template v-if="session.user?.is_admin">(start it in <RouterLink to="/system" class="link">System</RouterLink>)</template>
              <template v-else>(ask an admin)</template>
            </template>
          </p>
        </div>
        <input
          type="checkbox"
          class="toggle toggle-success toggle-lg"
          :checked="data.notifications_on"
          :disabled="toggling"
          aria-label="Send me notifications"
          @change="setNotifications(($event.target as HTMLInputElement).checked)"
        />
      </div>
    </SectionCard>

    <div class="grid gap-6 xl:grid-cols-3">
      <SectionCard title="Recent items" icon="bi-box-seam" class="xl:col-span-2">
        <template #actions>
          <RouterLink to="/items" class="btn btn-ghost btn-sm">View all <i class="bi bi-arrow-right"></i></RouterLink>
        </template>
        <ItemGallery :items="data.items" storage-key="dealWatcherDashboardView" compact />
      </SectionCard>

      <SectionCard title="Searches" icon="bi-search" flush>
        <template #actions>
          <RouterLink to="/queries" class="btn btn-ghost btn-sm">Manage <i class="bi bi-arrow-right"></i></RouterLink>
        </template>
        <ul v-if="data.queries.length" class="divide-y divide-base-300">
          <li v-for="query in data.queries" :key="query.query_id">
            <RouterLink
              :to="{ path: '/items', query: { query: query.query_id } }"
              class="flex items-center justify-between gap-2 px-5 py-3 hover:bg-base-200"
            >
              <span class="truncate font-medium">{{ query.display }}</span>
              <span class="shrink-0 text-xs text-base-content/60">{{ query.last_found_item ?? 'Never' }}</span>
            </RouterLink>
          </li>
        </ul>
        <div v-else class="p-6 text-center text-base-content/60">
          No searches yet.
          <RouterLink to="/queries" class="link link-primary">Create one</RouterLink>
        </div>
      </SectionCard>
    </div>
  </template>
</template>
