<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ItemGallery from '@/components/ItemGallery.vue'
import LoadState from '@/components/LoadState.vue'
import PageHeader from '@/components/PageHeader.vue'
import SectionCard from '@/components/SectionCard.vue'
import { api, errorMessage } from '@/lib/api'
import type { Item, QuerySummary } from '@/lib/types'

interface ItemsPage {
  items: Item[]
  queries: QuerySummary[]
  sort_options: { value: string; label: string }[]
  query: number | null
  sort: string
  limit: number
}

const route = useRoute()
const router = useRouter()
const data = ref<ItemsPage | null>(null)
const error = ref('')
const loading = ref(false)
const LIMITS = [10, 25, 50, 100, 250]

// The filters live in the URL (?query=&sort=&limit=), so a filtered list can be bookmarked or shared.
const filters = ref({ query: '', sort: 'newest', limit: 50 })

function fromRoute() {
  filters.value = {
    query: typeof route.query.query === 'string' ? route.query.query : '',
    sort: typeof route.query.sort === 'string' ? route.query.sort : 'newest',
    limit: Number(route.query.limit) || 50,
  }
}

async function load() {
  loading.value = true
  const params = new URLSearchParams({ sort: filters.value.sort, limit: String(filters.value.limit) })
  if (filters.value.query) params.set('query', filters.value.query)
  try {
    data.value = await api.get<ItemsPage>(`/api/items?${params}`)
    error.value = ''
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    loading.value = false
  }
}

function apply() {
  const query: Record<string, string> = { sort: filters.value.sort, limit: String(filters.value.limit) }
  if (filters.value.query) query.query = filters.value.query
  router.replace({ query })
}

watch(
  () => route.query,
  () => {
    if (route.name !== 'items') return
    fromRoute()
    load()
  },
)
onMounted(() => {
  fromRoute()
  load()
})

function selectedName() {
  return data.value?.queries.find((q) => String(q.query_id) === filters.value.query)?.display
}
</script>

<template>
  <PageHeader title="Items" icon="bi-box-seam" subtitle="Every listing your searches found." />

  <SectionCard class="mb-6">
    <form class="grid items-end gap-4 md:grid-cols-[2fr_1fr_1fr]" @change="apply" @submit.prevent="apply">
      <fieldset class="fieldset">
        <legend class="fieldset-legend">Search</legend>
        <select v-model="filters.query" class="select w-full">
          <option value="">All searches</option>
          <option v-for="query in data?.queries ?? []" :key="query.query_id" :value="String(query.query_id)">
            {{ query.display }}
          </option>
        </select>
      </fieldset>
      <fieldset class="fieldset">
        <legend class="fieldset-legend">Sort by</legend>
        <select v-model="filters.sort" class="select w-full">
          <option v-for="option in data?.sort_options ?? []" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>
      </fieldset>
      <fieldset class="fieldset">
        <legend class="fieldset-legend">Show</legend>
        <select v-model.number="filters.limit" class="select w-full">
          <option v-for="limit in LIMITS" :key="limit" :value="limit">{{ limit }} items</option>
        </select>
      </fieldset>
    </form>
  </SectionCard>

  <LoadState :loading="loading && !data" :error="error" @retry="load" />
  <SectionCard v-if="data" :title="filters.query ? `Items of “${selectedName() ?? filters.query}”` : 'All items'" icon="bi-collection">
    <template #actions>
      <span v-if="loading" class="loading loading-spinner loading-sm text-primary"></span>
      <span class="badge badge-ghost">{{ data.items.length }} shown</span>
    </template>
    <ItemGallery :items="data.items" storage-key="dealWatcherItemsView" :show-query="!filters.query" />
  </SectionCard>
</template>
