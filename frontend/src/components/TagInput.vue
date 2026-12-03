<script setup lang="ts">
import { ref } from 'vue'

// Words as removable badges (case-insensitive duplicates are ignored).
const tags = defineModel<string[]>({ required: true })
defineProps<{ inputId: string; placeholder?: string }>()
const draft = ref('')

function add() {
  const word = draft.value.trim()
  draft.value = ''
  if (word && !tags.value.some((t) => t.toLowerCase() === word.toLowerCase())) tags.value = [...tags.value, word]
}
const remove = (word: string) => (tags.value = tags.value.filter((t) => t !== word))
</script>

<template>
  <div>
    <div class="join w-full">
      <input
        :id="inputId"
        v-model="draft"
        type="text"
        class="input join-item w-full"
        :placeholder="placeholder"
        @keydown.enter.prevent="add"
      />
      <button type="button" class="btn join-item" @click="add"><i class="bi bi-plus-lg"></i> Add</button>
    </div>
    <div v-if="tags.length" class="mt-2 flex flex-wrap gap-2">
      <span v-for="tag in tags" :key="tag" class="badge badge-neutral gap-1">
        {{ tag }}
        <button type="button" class="cursor-pointer opacity-70 hover:opacity-100" :aria-label="`Remove ${tag}`" @click="remove(tag)">
          <i class="bi bi-x-circle-fill"></i>
        </button>
      </span>
    </div>
  </div>
</template>
