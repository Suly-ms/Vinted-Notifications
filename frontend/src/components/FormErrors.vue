<script setup lang="ts">
defineProps<{ errors: string[] }>()
</script>

<template>
  <div v-if="errors.length" role="alert" class="alert alert-error alert-soft items-start">
    <i class="bi bi-exclamation-octagon-fill mt-0.5"></i>
    <ul class="list-inside list-disc text-sm">
      <li v-for="error in errors" :key="error">{{ error }}</li>
    </ul>
  </div>
</template>
