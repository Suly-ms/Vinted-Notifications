<script setup lang="ts">
defineProps<{ loading: boolean; error: string }>()
defineEmits<{ retry: [] }>()
</script>

<template>
  <div v-if="error" role="alert" class="alert alert-error">
    <i class="bi bi-x-circle-fill"></i>
    <span>{{ error }}</span>
    <button type="button" class="btn btn-sm" @click="$emit('retry')">Retry</button>
  </div>
  <div v-else-if="loading" class="flex justify-center py-16">
    <span class="loading loading-spinner loading-lg text-primary"></span>
  </div>
</template>
