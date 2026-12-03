<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import type { Brand } from '@/lib/types'

// Brand autocomplete backed by /api/brands (Vinted's brand list for the chosen site).
const brands = defineModel<Brand[]>({ required: true })
const props = defineProps<{ domain: string; inputId: string }>()

const keyword = ref('')
const suggestions = ref<Brand[]>([])
const message = ref('')
const open = ref(false)
const active = ref(0)
let timer: ReturnType<typeof setTimeout> | undefined
let requestId = 0
const root = ref<HTMLElement | null>(null)

function formatCount(count = 0) {
  if (count >= 1e6) return `${(count / 1e6).toFixed(1).replace(/\.0$/, '')}M items`
  if (count >= 1e3) return `${Math.round(count / 1e3)}k items`
  return `${count} items`
}

const taken = (brand: Brand) => brands.value.some((b) => b.id === brand.id)

function close() {
  open.value = false
  suggestions.value = []
  message.value = ''
}

async function lookup() {
  const q = keyword.value.trim()
  if (q.length < 2) return close()
  const current = ++requestId
  open.value = true
  message.value = 'Searching…'
  suggestions.value = []
  try {
    const params = new URLSearchParams({ q, domain: props.domain })
    const response = await fetch(`/api/brands?${params}`, { credentials: 'same-origin' })
    const data = (await response.json()) as { brands?: Brand[]; error?: string }
    if (current !== requestId) return // a newer search is running
    suggestions.value = data.brands ?? []
    active.value = suggestions.value.findIndex((b) => !taken(b))
    message.value = data.error ?? (suggestions.value.length ? '' : 'No brand found')
  } catch {
    if (current === requestId) message.value = 'Brand search is unavailable right now.'
  }
}

watch(keyword, () => {
  clearTimeout(timer)
  timer = setTimeout(lookup, 300)
})
watch(() => props.domain, close)

function pick(brand: Brand) {
  if (!taken(brand)) brands.value = [...brands.value, { id: brand.id, title: brand.title }]
  keyword.value = ''
  close()
}

function remove(brand: Brand) {
  brands.value = brands.value.filter((b) => b.id !== brand.id)
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') return close()
  if (!suggestions.value.length) return
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault()
    const step = event.key === 'ArrowDown' ? 1 : -1
    const n = suggestions.value.length
    active.value = (active.value + step + n) % n
  } else if (event.key === 'Enter') {
    // Enter picks the highlighted brand instead of submitting the form.
    event.preventDefault()
    const brand = suggestions.value[active.value]
    if (brand && !taken(brand)) pick(brand)
  }
}

function onDocumentClick(event: MouseEvent) {
  if (root.value && !root.value.contains(event.target as Node)) close()
}
document.addEventListener('click', onDocumentClick)
onBeforeUnmount(() => {
  document.removeEventListener('click', onDocumentClick)
  clearTimeout(timer)
})
</script>

<template>
  <div ref="root" class="relative">
    <label class="input w-full">
      <i class="bi bi-tag opacity-50"></i>
      <input
        :id="inputId"
        v-model="keyword"
        type="text"
        class="grow"
        autocomplete="off"
        placeholder="Type a brand name, then pick it"
        role="combobox"
        :aria-expanded="open"
        @keydown="onKeydown"
      />
    </label>
    <ul
      v-if="open"
      class="menu absolute z-50 mt-1 max-h-64 w-full flex-nowrap overflow-y-auto rounded-box border border-base-300 bg-base-100 p-1 shadow-lg"
      role="listbox"
    >
      <li v-if="message" class="menu-disabled"><span class="text-sm">{{ message }}</span></li>
      <li v-for="(brand, index) in suggestions" :key="brand.id" :class="{ 'menu-disabled': taken(brand) }">
        <button
          type="button"
          class="flex justify-between"
          :class="{ 'menu-active': index === active }"
          :disabled="taken(brand)"
          @click="pick(brand)"
        >
          <span>{{ brand.title }}</span>
          <span class="text-xs opacity-60">{{ formatCount(brand.item_count) }}</span>
        </button>
      </li>
    </ul>
    <div v-if="brands.length" class="mt-2 flex flex-wrap gap-2">
      <span v-for="brand in brands" :key="brand.id" class="badge badge-secondary gap-1">
        {{ brand.title }}
        <button type="button" class="cursor-pointer opacity-70 hover:opacity-100" :aria-label="`Remove ${brand.title}`" @click="remove(brand)">
          <i class="bi bi-x-circle-fill"></i>
        </button>
      </span>
    </div>
  </div>
</template>
