<script setup lang="ts">
import { ref } from 'vue'

defineProps<{ src: string | null; alt: string; size?: string }>()
const broken = ref(false)
</script>

<template>
  <img
    v-if="src && !broken"
    :src="src"
    :alt="alt"
    loading="lazy"
    referrerpolicy="no-referrer"
    class="rounded-lg object-cover"
    :class="size ?? 'size-12'"
    @error="broken = true"
  />
  <div v-else class="flex items-center justify-center rounded-lg bg-base-200 text-base-content/40" :class="size ?? 'size-12'">
    <i class="bi bi-image"></i>
  </div>
</template>
