<script setup lang="ts">
import { ref, watch } from 'vue'
import ItemThumb from '@/components/ItemThumb.vue'
import type { Item } from '@/lib/types'

// Items as cards or as a table; the choice is remembered per place (storageKey).
const props = withDefaults(defineProps<{ items: Item[]; storageKey: string; compact?: boolean; showQuery?: boolean }>(), {
  compact: false,
  showQuery: true,
})

const view = ref<'cards' | 'list'>(localStorage.getItem(props.storageKey) === 'list' ? 'list' : 'cards')
watch(view, (value) => localStorage.setItem(props.storageKey, value))
defineExpose({ view })

const ALREADY_ONLINE = 'Already online when the search started: stored, not notified'
</script>

<template>
  <div>
    <div class="mb-4 flex justify-end">
      <div class="join" role="group" aria-label="Display">
        <button type="button" class="btn join-item btn-sm" :class="{ 'btn-active btn-primary': view === 'cards' }" @click="view = 'cards'">
          <i class="bi bi-grid-3x3-gap-fill"></i> Cards
        </button>
        <button type="button" class="btn join-item btn-sm" :class="{ 'btn-active btn-primary': view === 'list' }" @click="view = 'list'">
          <i class="bi bi-list-ul"></i> List
        </button>
      </div>
    </div>

    <p v-if="!items.length" class="py-10 text-center text-base-content/60">
      <i class="bi bi-inbox mb-2 block text-3xl"></i>No items found
    </p>

    <div
      v-else-if="view === 'cards'"
      class="grid gap-4"
      :class="compact ? 'grid-cols-2 sm:grid-cols-3 xl:grid-cols-4' : 'grid-cols-2 md:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-5'"
    >
      <article
        v-for="(item, index) in items"
        :key="`${item.source}-${item.url ?? index}`"
        class="card card-sm border border-base-300 bg-base-100 shadow-sm transition hover:-translate-y-0.5 hover:shadow-md"
      >
        <figure class="relative aspect-square bg-base-200">
          <ItemThumb :src="item.photo_url" :alt="item.title" size="size-full rounded-none" />
          <span class="badge badge-neutral badge-sm absolute top-2 left-2">{{ item.source_label }}</span>
          <span
            v-if="showQuery"
            class="badge badge-primary badge-sm absolute top-2 right-2 max-w-[60%] truncate"
            :title="item.query"
          >
            <i class="bi bi-search"></i> {{ item.query }}
          </span>
        </figure>
        <div class="card-body gap-1">
          <h3 class="line-clamp-2 text-sm font-semibold" :title="item.title">{{ item.title }}</h3>
          <span v-if="!item.notified" class="badge badge-ghost badge-xs" :title="ALREADY_ONLINE">Already online</span>
          <p class="text-lg font-bold">{{ item.price }} {{ item.currency }}</p>
          <p v-if="item.total" class="text-xs text-base-content/60">
            {{ item.total }} {{ item.currency }} total<template v-if="item.costs"> ({{ item.costs }})</template>
          </p>
          <p class="text-xs text-base-content/50"><i class="bi bi-calendar3"></i> {{ item.timestamp }}</p>
          <div class="card-actions mt-2">
            <a v-if="item.url" :href="item.url" target="_blank" rel="noopener noreferrer" class="btn btn-primary btn-sm btn-block">
              <i class="bi bi-box-arrow-up-right"></i> View on {{ item.source_label }}
            </a>
          </div>
        </div>
      </article>
    </div>

    <div v-else class="overflow-x-auto">
      <table class="table table-zebra">
        <thead>
          <tr>
            <th></th>
            <th>Title</th>
            <th>Price</th>
            <th v-if="showQuery">Search</th>
            <th>Source</th>
            <th>Date</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(item, index) in items" :key="`${item.source}-${item.url ?? index}`">
            <td class="w-16"><ItemThumb :src="item.photo_url" :alt="item.title" /></td>
            <td class="min-w-48">
              {{ item.title }}
              <span v-if="!item.notified" class="badge badge-ghost badge-xs ml-1" :title="ALREADY_ONLINE">Already online</span>
            </td>
            <td class="whitespace-nowrap">
              <span class="font-semibold">{{ item.price }} {{ item.currency }}</span>
              <div v-if="item.total" class="text-xs text-base-content/60">
                {{ item.total }} {{ item.currency }} total<template v-if="item.costs"> ({{ item.costs }})</template>
              </div>
            </td>
            <td v-if="showQuery" class="max-w-48 truncate" :title="item.query">{{ item.query }}</td>
            <td><span class="badge badge-neutral badge-sm">{{ item.source_label }}</span></td>
            <td class="whitespace-nowrap text-sm">{{ item.timestamp }}</td>
            <td>
              <a v-if="item.url" :href="item.url" target="_blank" rel="noopener noreferrer" class="btn btn-primary btn-xs">
                <i class="bi bi-box-arrow-up-right"></i> View
              </a>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
