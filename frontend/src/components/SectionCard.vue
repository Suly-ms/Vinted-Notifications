<script setup lang="ts">
defineProps<{ title?: string; icon?: string; flush?: boolean }>()
</script>

<template>
  <section class="card border border-base-300 bg-base-100 shadow-sm">
    <div v-if="title || $slots.actions" class="flex flex-wrap items-center justify-between gap-2 border-b border-base-300 px-5 py-3">
      <h2 class="flex items-center gap-2 font-semibold">
        <i v-if="icon" class="bi text-primary" :class="icon"></i>{{ title }}
      </h2>
      <div class="flex flex-wrap items-center gap-2"><slot name="actions" /></div>
    </div>
    <div :class="flush ? '' : 'card-body p-5'"><slot /></div>
  </section>
</template>
