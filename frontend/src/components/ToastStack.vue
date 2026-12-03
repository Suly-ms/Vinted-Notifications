<script setup lang="ts">
import { dismiss, toasts } from '@/lib/toast'

const ALERT = { success: 'alert-success', warning: 'alert-warning', error: 'alert-error' } as const
const ICON = {
  success: 'bi-check-circle-fill',
  warning: 'bi-exclamation-triangle-fill',
  error: 'bi-x-circle-fill',
} as const
</script>

<template>
  <div class="toast toast-top toast-end z-[100] mt-14" aria-live="polite">
    <TransitionGroup name="toast">
      <div
        v-for="toast in toasts"
        :key="toast.id"
        role="alert"
        class="alert max-w-sm whitespace-normal shadow-lg"
        :class="ALERT[toast.status]"
      >
        <i class="bi" :class="ICON[toast.status]"></i>
        <span>{{ toast.message }}</span>
        <button type="button" class="btn btn-ghost btn-xs btn-circle" aria-label="Close" @click="dismiss(toast.id)">
          <i class="bi bi-x-lg"></i>
        </button>
      </div>
    </TransitionGroup>
  </div>
</template>

<style scoped>
.toast-enter-active,
.toast-leave-active {
  transition: all 0.25s ease;
}
.toast-enter-from,
.toast-leave-to {
  opacity: 0;
  transform: translateX(1rem);
}
</style>
