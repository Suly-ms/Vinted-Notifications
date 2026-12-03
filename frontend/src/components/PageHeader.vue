<script setup lang="ts">
defineProps<{ title: string; icon?: string; subtitle?: string }>()
</script>

<template>
  <div class="mb-6 flex flex-wrap items-center justify-between gap-3">
    <div>
      <h1 class="flex items-center gap-2 text-2xl font-bold">
        <i v-if="icon" class="bi text-primary" :class="icon"></i>{{ title }}
      </h1>
      <p v-if="subtitle" class="mt-1 text-sm text-base-content/60">{{ subtitle }}</p>
    </div>
    <div class="flex flex-wrap items-center gap-2"><slot /></div>
  </div>
</template>
